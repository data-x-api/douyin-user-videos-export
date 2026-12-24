#!/usr/bin/env python3
"""抖音博主作品导出：给主页链接（分享文字也行）或 sec_uid，这个账号发过的视频一页页导出成 CSV，可选 JSON。
Export a Douyin creator's videos (caption, likes, comments, shares, saves, time) to CSV, optionally JSON.

    python3 dy_user_videos.py https://www.douyin.com/user/MS4wLjABAAAA...      # 默认 5 页，约 100 条
    python3 dy_user_videos.py "长按复制此条消息…… https://v.douyin.com/xxxx/" --since 2026-11-01
    python3 dy_user_videos.py --file creators.txt --all --max-spend 1 --json    # 一行一个博主，拉到最后一页

Python 3.9+，只用标准库。Key 从环境变量 DATAXAPI_API_KEY 读，或同目录的 .env。
没有 Key 时只打印这次要拉多少页、预计花多少、去哪领试用，不调用收费接口。
"""

from __future__ import annotations

import argparse
import csv
import json
import os
import re
import sqlite3
import sys
import time
import uuid
from datetime import datetime, timedelta, timezone
from decimal import ROUND_CEILING, Decimal
from pathlib import Path
from urllib.error import HTTPError, URLError
from urllib.parse import urlencode
from urllib.request import HTTPRedirectHandler, Request, build_opener


class Stay(HTTPRedirectHandler):
    """不跟跳转：urllib 跳到别的域名也会带着 Key。"""

    def redirect_request(self, *_):
        return None


urlopen = build_opener(Stay).open

API = "https://api.dataxapi.com/v1/"
SOURCE = "gh-douyin-user-videos-export"  # 也写进输出目录的进度里，换一种装法接着跑不会对不上
CALLER = "pypi-douyin-user-videos-export" if __package__ else SOURCE  # 从 PyPI 装的，来源另记
SITE = "https://dataxapi.com"
SIGN_UP = f"{SITE}/zh/signin/?ref={CALLER}&button={CALLER}"
HERE = Path(__file__).resolve().parent
# 平台接口和作品标识集中在这里，转写与续跑只处理统一的作品和逐字稿字段。
PLATFORM = {
    "list": "douyin.users.videos.list",
    "transcript": "douyin.videos.transcript.get",
    "profile_id": re.compile(r"MS4wLjABAAAA[0-9A-Za-z_-]{20,}"),
    "profile_path": "/user/",
    "profile_param": "id",
    "page_size": 20,
    "domain": "douyin.com",
    "video_link": re.compile(r"douyin\.com/(?:video|note)/\d|modal_id=\d"),
    "max_seconds": 7200,  # 2026-12-23，公开目录的转写时长上限
    "target": lambda video: {"id": video["video_id"]} if video["video_id"] else {"url": video["url"]},
}
VIDEOS, TRANSCRIPT = PLATFORM["list"], PLATFORM["transcript"]
PER_PAGE = PLATFORM["page_size"]
FALLBACK_PRICE = Decimal("0.002")  # 2026-12-23，仅供离线预览
FATAL = {"unauthorized", "forbidden", "insufficient_balance", "max_price_exceeded", "key_disabled",
         "account_suspended", "key_scope_denied", "key_budget_exceeded", "run_budget_exceeded",
         "cost_cap_exceeded", "uncharged_cost_limit", "idempotency_conflict", "run_expired"}
BEIJING = timezone(timedelta(hours=8))


class Stop(Exception):
    """这一个博主没拉完；已拿到的照样存下。"""


class Fatal(Exception):
    """Key、余额这类问题，后面的博主也拉不了。"""


class Budget(Stop):
    """下一次请求会超过 --max-spend。"""


def load_env(path: Path) -> None:
    if not path.exists():
        return
    for line in path.read_text(encoding="utf-8").splitlines():
        name, sep, value = line.strip().partition("=")
        if sep and name and not name.startswith("#"):
            os.environ.setdefault(name.strip(), value.strip().strip('"').strip("'"))


def pricing(capability: str) -> dict:
    request = Request(f"{API}catalog/capabilities/{capability}", headers={"User-Agent": CALLER, "X-Source": CALLER})
    try:
        with urlopen(request, timeout=60) as response:
            info = json.load(response)["data"]["capability"]["pricing"]
        keys = ["price"] + (["max_charge", "per_minute"] if capability == TRANSCRIPT else [])
        return {k: Decimal(str(info[k])) for k in keys}
    except (OSError, ValueError, KeyError, TypeError, ArithmeticError) as error:
        raise Stop(f"未读到 {capability} 现价，请稍后再试") from error


class Journal:
    """Persist each page and reserve its maximum cost before sending the request."""

    def __init__(self, folder, inputs, limit):
        folder.mkdir(parents=True, exist_ok=True)
        path = folder / ".pages.sqlite3"
        self.db = sqlite3.connect(path)
        self.limit = limit
        signature = json.dumps(inputs, sort_keys=True, default=str)
        with self.db:
            self.db.execute("CREATE TABLE IF NOT EXISTS job (id INTEGER PRIMARY KEY, inputs TEXT)")
            self.db.execute("INSERT OR IGNORE INTO job VALUES (1, ?)", (signature,))
            self.db.execute("""CREATE TABLE IF NOT EXISTS pages
                (request TEXT PRIMARY KEY, token TEXT, created REAL, cost TEXT, response TEXT)""")
            self.db.execute("CREATE INDEX IF NOT EXISTS pages_cost ON pages(cost)")
            self.db.execute("CREATE TABLE IF NOT EXISTS missed (target TEXT PRIMARY KEY)")
        if self.db.execute("SELECT inputs FROM job").fetchone()[0] != signature:
            self.db.close()
            raise Stop("Different task or inputs. Use a new --out directory.")
        self.used = set()

    @property
    def total(self):
        return sum((Decimal(cost) * count for cost, count in
                    self.db.execute("SELECT cost,count(*) FROM pages GROUP BY cost")), Decimal(0))

    def start(self, capability, params, price, sequence=0):
        parts = [capability, params]
        if sequence:
            parts.append(sequence)  # 同一 job 每次确认仍在处理后，下次轮询用新请求标识
        request = json.dumps(parts, sort_keys=True)
        if request in self.used and capability != TRANSCRIPT:
            raise Stop("Repeated request or cursor. Stopped to prevent a loop.")
        self.used.add(request)
        with self.db:
            self.db.execute("BEGIN IMMEDIATE")
            saved = self.db.execute("SELECT token, created, cost, response FROM pages WHERE request=?",
                                    (request,)).fetchone()
            if saved and saved[3] is not None:
                return request, None, json.loads(saved[3])
            if saved and time.time() - saved[1] > 23 * 3600:
                raise Stop("Unconfirmed request older than 23h. Check usage before starting a new run.")
            reserve = max(price, Decimal(saved[2])) if saved else price
            if self.total + reserve - (Decimal(saved[2]) if saved else 0) > self.limit:
                raise Budget(f"下一次需要预留 {usd(reserve)}，会超过累计上限 {usd(self.limit)}")
            token = saved[0] if saved else str(uuid.uuid4())
            self.db.execute("INSERT OR REPLACE INTO pages VALUES (?, ?, ?, ?, NULL)",
                            (request, token, saved[1] if saved else time.time(), str(reserve)))
        return request, token, None

    def release(self, request):
        with self.db:
            self.db.execute("DELETE FROM pages WHERE request=? AND response IS NULL", (request,))
        self.used.discard(request)

    def finish(self, request, body):
        with self.db:
            # A replay can report zero even when the original request was billed.
            amount = None if body.get("replayed") or body["meta"].get("replayed") else body["meta"]["billing"].get("amount")
            self.db.execute("UPDATE pages SET cost=COALESCE(?,cost),response=? WHERE request=?",
                            (None if amount is None else str(amount), json.dumps(body), request))


def distinct(items, seen):
    for item in items:
        key = item.get("id") or item.get("url")
        if key and key in seen:
            continue
        if key:
            seen.add(key)
        yield item


class Api:
    journal = None
    generation = 0

    def __init__(self, key: str, max_spend: Decimal, prices: dict[str, Decimal]):
        self.key, self.max_spend, self.prices = key, max_spend, prices
        self.calls: list[dict] = []

    @property
    def charged(self) -> Decimal:
        return sum((Decimal(str(c.get("charged") or 0)) for c in self.calls), Decimal(0))

    def call(self, capability: str, calls: int = 1, *, sequence=0, wait=0, **params) -> dict:
        price = self.prices[capability] * calls
        if "job" in params:
            match = re.match(r"^tr_(\d{3})_", params["job"])
            if not match:
                raise Stop("无法从排队凭证确定费用，已暂停")
            price = self.rate["price"] + int(match[1]) * self.rate["per_minute"]
        if not self.journal and self.charged + price > self.max_spend:
            raise Budget(f"再拉一页就超过 --max-spend {usd(self.max_spend)}")
        params = {k: v for k, v in params.items() if v not in (None, "")}
        token = str(uuid.uuid4())
        if self.journal:
            ref, token, saved = self.journal.start(capability, params, price, sequence)
            if saved is not None:
                if capability == VIDEOS:
                    print("  从本地读取作品页")
                saved["meta"]["billing"]["amount"] = "0"
                return saved
        if wait:
            print(f"  正在转写，{wait} 秒后取回…", flush=True)
            time.sleep(wait)
        request = Request(
            API + capability.replace(".", "/") + "?" + urlencode({**params, "view": "full"}),
            headers={
                "Authorization": f"Bearer {self.key}",
                "X-Source": CALLER,
                "User-Agent": CALLER,
                "Idempotency-Key": token,
                "X-Max-Price": str(price),
            },
        )
        record = {"capability": capability, "params": params}
        for attempt in (1, 2):
            if self.calls or attempt == 2:
                time.sleep(1.1)  # 试用 Key 每秒 1 次
            try:
                with urlopen(request, timeout=120) as response:
                    body = json.load(response)
                if self.journal:
                    self.journal.finish(ref, body)
                billing = body.get("meta", {}).get("billing") or {}
                record.update(request_id=body.get("request_id"), charged=billing.get("amount") or "0")
                self.calls.append(record)
                return body
            except HTTPError as error:
                try:
                    answer = json.load(error)
                except ValueError:
                    answer = {}
                finally:
                    error.close()
                fatal = answer.get("code") in FATAL or error.code in (401, 402, 403)
                released = answer.get("charged") is False and answer.get("retry") != "same_key"
                if (capability == VIDEOS and self.journal and answer.get("code") == "cursor_expired"
                        and answer.get("charged") is False and TRANSCRIPT in self.prices):
                    with self.journal.db:
                        self.journal.db.execute("DELETE FROM pages WHERE request=?", (ref,))
                        self.journal.db.execute("UPDATE batch SET generation=generation+1")
                    raise Stop("翻页凭证过期，重跑将重新读取列表并复用已存逐字稿") from error
                if not fatal and capability == TRANSCRIPT and answer.get("code") == "not_found":
                    # 明确无口播或不可见的结果不再请求。
                    amount = answer.get("amount") if answer.get("charged") else "0"
                    body = {"unavailable": answer.get("why") or answer.get("reason") or answer.get("code"),
                            "meta": {"billing": {"amount": amount}}}
                    self.journal.finish(ref, body)
                    record.update(request_id=answer.get("request_id"), charged=amount)
                    self.calls.append(record)
                    return body
                if released and self.journal:
                    self.journal.release(ref)
                retry = answer.get("retry") in ("yes", "once", "same_key") or (not answer and error.code in (429, 500, 502, 503, 504))
                if not fatal and not answer.get("charged") and attempt == 1 and retry:
                    time.sleep(min(int(answer.get("retry_after_seconds") or 3), 30))
                    if released:
                        token = self.journal.start(capability, params, price, sequence)[1] if self.journal else str(uuid.uuid4())
                        request.add_header("Idempotency-Key", token)
                    continue
                record.update(request_id=answer.get("request_id"), status=answer.get("code") or f"http_{error.code}",
                              charged=answer.get("amount") if answer.get("charged") else "0")
                self.calls.append(record)
                message = answer.get("message_zh") or answer.get("message") or f"HTTP {error.code}"
                if answer.get("problems"):
                    message += "：" + "；".join(answer["problems"])
                if answer.get("code") == "insufficient_balance":
                    message += f"。充值：{answer.get('top_up_url') or SITE + '/zh/console/?ref=' + CALLER}"
                if fatal:
                    raise Fatal(message) from error
                raise Stop(message) from error
            except (URLError, OSError, ValueError) as error:
                if attempt == 1:
                    continue
                record.update(status="unreachable", charged="0")
                self.calls.append(record)
                raise Stop(f"连不上接口（{error}）") from error
        raise AssertionError


# ---------- 输出 ----------

def usd(amount: Decimal) -> str:
    text = f"{amount:.6f}".rstrip("0")
    whole, _, frac = text.partition(".")
    return f"${whole}.{frac.ljust(2, '0')}"


def cell(value) -> str:
    """CSV 单元格；表格软件会当公式执行的内容前面加一个 '，按文字存。"""
    if value is None:
        return ""
    text = str(value)
    return "'" + text if text[:1] in ("=", "+", "-", "@") and not re.fullmatch(r"-?\d+(\.\d+)?", text) else text


def beijing(utc: str | None) -> str:
    if not utc:
        return ""
    try:
        return datetime.fromisoformat(utc.replace("Z", "+00:00")).astimezone(BEIJING).strftime("%Y-%m-%d %H:%M:%S")
    except ValueError:
        return ""


COLUMNS = ["author_name", "author_id", "video_id", "url", "published_at_beijing", "published_at_utc", "is_pinned",
           "text", "hashtags", "likes", "comments", "shares", "saves", "duration_s", "categories", "cover_url", "video_url"]


def row(item: dict) -> dict:
    author, metrics, ext = item.get("author") or {}, item.get("metrics") or {}, item.get("ext") or {}
    return {
        "author_name": author.get("name"), "author_id": author.get("id"), "video_id": item.get("id"), "url": item.get("url"),
        "published_at_beijing": beijing(item.get("published_at")), "published_at_utc": item.get("published_at"),
        "is_pinned": "yes" if item.get("is_pinned") else "", "text": item.get("text"),
        "hashtags": " ".join(item.get("hashtags") or []), "likes": metrics.get("likes"), "comments": metrics.get("comments"),
        "shares": metrics.get("shares"), "saves": metrics.get("favorites"), "duration_s": ext.get("duration"),
        "categories": " / ".join(ext.get("categories") or []), "cover_url": ext.get("cover_url"), "video_url": ext.get("video_url"),
    }


def save(name: str, rows: list[dict], raw: dict, out: Path, as_json: bool) -> list[Path]:
    out.mkdir(parents=True, exist_ok=True)
    path = out / f"{name}.csv"
    columns = COLUMNS + (["transcript_status", "transcript_file"] if "transcript_status" in rows[0] else [])
    draft = path.with_suffix(".csv.tmp")
    with draft.open("w", encoding="utf-8-sig", newline="") as file:  # 带 BOM，表格软件直接打开中文不乱码
        writer = csv.writer(file)
        writer.writerow(columns)
        for r in rows:
            writer.writerow([cell(r.get(c)) for c in columns])
    draft.replace(path)
    written = [path]
    if as_json:
        path = out / f"{name}.json"
        path.write_text(json.dumps(raw, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        written.append(path)
    return written


# ---------- 拉一个博主 ----------

def export(api: Api, creator: dict, args) -> tuple[list[dict], dict, str | None]:
    raw: dict = {"input": creator["label"], "videos": []}
    author = creator["params"].get(PLATFORM["profile_param"])
    stopped = None
    try:
        cursor, page, seen, ordinary_count = None, 0, set(), 0
        while args.all or page < args.pages:
            page += 1
            # 给的是视频链接时，第一页先查发布者，另收一次
            body = api.call(VIDEOS, sequence=api.generation, calls=2 if page == 1 and creator.get("video_link") else 1, cursor=cursor, **creator["params"])
            for item in body["data"]["items"]:
                actual = (item.get("author") or {}).get("id")
                if actual and author and actual != author:
                    raise Stop("作品发布者不一致，已停止合并")
                author = author or actual
            items = list(distinct(body["data"]["items"], seen))
            info = body.get("page") or {}
            print(f"  第 {page} 页：{len(items)} 条，扣费 {usd(Decimal(str(body['meta']['billing']['amount'])))}")
            if page == 1 and not items:
                print("  没有作品（也可能是链接不对、账号不存在或设了私密）")
            fresh = [i for i in items if not args.since or (i.get("published_at") or "") >= args.since]
            raw["videos"] += fresh
            ordinary = [i for i in items if not i.get("is_pinned")]
            ordinary_count += sum(not i.get("is_pinned") for i in fresh)
            if args.limit and ordinary_count >= args.limit:
                break
            if args.since and any(i.get("published_at") and i["published_at"] < args.since for i in ordinary):
                break
            cursor = info.get("next_cursor")
            if info.get("has_more") and not cursor:
                raise Stop("Missing cursor for the next page.")
            if not info.get("has_more"):
                break
    except Budget as reason:
        stopped = f"{reason}，停在这里"
    except Stop as reason:
        stopped = str(reason)
    if args.limit:
        raw["videos"].sort(key=lambda i: i.get("published_at") or "", reverse=True)
        raw["videos"] = raw["videos"][:args.limit]
    rows = [row(item) for item in raw["videos"]]
    raw["author_id"] = next((r["author_id"] for r in rows if r.get("author_id")), None)
    return rows, raw, stopped


def transcribe(api, video):
    if not (video["video_id"] or video["url"]):
        return "缺少作品标识", ""
    if video.get("duration_s") and float(video["duration_s"]) > PLATFORM["max_seconds"]:
        return "超过转写时长上限", ""
    target = PLATFORM["target"](video)
    wait = 0
    sequence = 0
    deadline = time.monotonic() + 3600
    while True:
        if time.monotonic() > deadline:
            raise Stop("本条已等一小时，请在凭证有效期内续跑")
        result = api.call(TRANSCRIPT, sequence=sequence, wait=wait, **target)
        if "unavailable" in result:
            why = result["unavailable"]
            return {"no_speech": "未识别到人声", "no_video": "非视频作品",
                    "job_gone": "排队凭证失效"}.get(why, f"无法获取（{why}）"), ""
        item = result["data"]["item"]
        if item.get("post_id") and video["video_id"] and str(item["post_id"]) != str(video["video_id"]):
            raise Stop("逐字稿和作品编号不符")
        if item.get("status") != "processing":
            text = (item.get("text") or "").strip()
            return ("已转写", text) if text else ("未返回文字", "")
        if not item.get("job"):
            raise Stop("正在处理但未收到排队凭证")
        target = {"job": item["job"]}
        wait = max(1, int(item.get("retry_after_seconds") or 5))
        sequence += 1


def write_md(path, text):
    draft = path.with_suffix(".md.tmp")
    draft.write_text(text, encoding="utf-8")
    draft.replace(path)


def transcripts(api, rows, stem, args, raw, stopped):
    folder = args.out / stem
    folder.mkdir(exist_ok=True)
    combined = folder / "all.md"
    for video in rows:
        video.update(transcript_status="待转写", transcript_file="")
    db = api.journal.db
    prior = {key for key, in db.execute("SELECT target FROM missed")}
    parts, consecutive = {}, 0
    order = sorted(enumerate(rows, 1), key=lambda pair: (pair[1]["video_id"] or pair[1]["url"]) not in prior)
    try:
        for n, video in ([] if stopped else order):
            target = video["video_id"] or video["url"]
            try:
                status, text = transcribe(api, video)
            except Budget:
                raise
            except Stop as error:
                with db:
                    db.execute("INSERT OR IGNORE INTO missed VALUES (?)", (target,))
                status, text = "这次没取到", ""
                consecutive += 1
                print(f"  作品 {target}：{error}", file=sys.stderr)
            else:
                with db:
                    db.execute("DELETE FROM missed WHERE target=?", (target,))
                consecutive = 0
            label = re.sub(r"[^a-zA-Z0-9_-]", "_", str(video["video_id"] or f"missing-{n}"))
            path = folder / f"video-{label}.md"
            block = (f"## {video['published_at_beijing']} · {label}\n\n"
                     f"原作 {video['url'] or '无链接'}\n\n口播状态 {status}\n\n{text}\n")
            write_md(path, block)
            video.update(transcript_status=status, transcript_file=path.relative_to(args.out).as_posix())
            parts[n] = block
            print(f"  [{len(parts)}/{len(rows)}] {label} {status}", flush=True)
            if consecutive >= 3:
                raise Stop("连续 3 条没取到，稍后重跑")
    finally:
        pending = sum(r["transcript_status"] == "待转写" for r in rows)
        missing = sum(r["transcript_status"] == "这次没取到" for r in rows)
        if pending and combined.exists():
            # 更新中断时保留上一批完整的作品表和合并稿。
            combined = folder / "all.partial.md"
            stem += ".partial"
        write_md(combined, "\n".join(["# 口播逐字稿\n"] + [parts[n] for n in sorted(parts)]))
        paths = save(stem, rows, raw, args.out, args.json)
        print(f"  合并文件 {combined}，已列出 {len(rows)} 条，待转写 {pending} 条")
        if missing:
            print(f"  这次没取到 {missing} 条，原命令重跑会优先补取。")
    return paths


# ---------- 没有 Key：预览 ----------

def preview(creators: list[dict], args, price: Decimal, live: bool, reason: str) -> None:
    print(reason + "\n")
    if args.transcribe:
        scope = f"最近 {args.limit} 条" if args.limit else ("全部可见作品" if args.all else f"最多 {args.pages} 页")
        print(f"每位博主 {scope}，作品表每页 {usd(price)}，含逐字稿，整个目录累计上限 {usd(args.max_spend)}")
        print(f"领取 Key：{SIGN_UP}")
        return
    print(f"现价：每页 {usd(price)}，一页最多 {PER_PAGE} 条作品（{'刚从公开价目读到' if live else '没读到公开价目，按默认价算'}）")
    extra_calls = sum(bool(creator.get("video_link")) for creator in creators)
    for creator in creators:
        extra = "；已计入作品链接查发布者的一次费用" if creator.get("video_link") else ""
        if args.all:
            print(f"  {creator['label']}：拉到最后一页，最多花到 --max-spend {usd(args.max_spend)} 为止{extra}")
        else:
            limit = f"，或拉到早于 {args.since} 的作品为止" if args.since else ""
            print(f"  {creator['label']}：最多 {args.pages} 页{limit}，最多 {usd(price * (args.pages + int(bool(creator.get('video_link')))))}{extra}")
    if not args.all:
        print(f"  {len(creators)} 个博主合计最多 {usd(price * (args.pages * len(creators) + extra_calls))}")
    print(f"  整次运行不会超过 --max-spend {usd(args.max_spend)}")
    thousand = (Decimal(1000) / PER_PAGE).to_integral_value(rounding=ROUND_CEILING) * price
    print(f"\n导出 1,000 条作品大约 {usd(thousand)}（一页约 20 条，{int(1000 / PER_PAGE)} 页）")
    sample = HERE / "examples" / "cctvnews.csv"
    if sample.exists():
        with sample.open(encoding="utf-8-sig", newline="") as file:
            first = next(csv.DictReader(file), None)
        if first:
            print("\n真实输出的一行（examples/cctvnews.csv）：")
            for column in ("author_name", "published_at_beijing", "text", "likes", "comments", "shares", "saves", "duration_s"):
                value = first.get(column, "")
                print(f"  {column:<21} {value if len(value) <= 60 else value[:57] + '...'}")
    print(f"\n领 Key（注册可免费试用，不用绑卡）：{SIGN_UP}")
    print("然后 export DATAXAPI_API_KEY=...（或写进 .env），再跑一次同样的命令。")


def creators_from(args, parser) -> list[dict]:
    given = list(args.creators)
    if args.file:
        given += [line.strip() for line in Path(args.file).read_text(encoding="utf-8").splitlines() if line.strip() and not line.startswith("#")]
    if not given:
        parser.error("给一个博主主页链接、分享文字或 sec_uid，或用 --file 给一个列表")
    found, seen = [], set()
    for text in given:
        text = text.strip()
        match = PLATFORM["profile_id"].search(text)
        if match and (text == match.group(0) or PLATFORM["profile_path"] in text):
            creator = {"label": match.group(0)[:24] + "...", "params": {PLATFORM["profile_param"]: match.group(0)}}
        elif PLATFORM["domain"] in text:
            creator = {"label": text if len(text) <= 60 else text[:57] + "...", "params": {"url": text},
                       "video_link": bool(PLATFORM["video_link"].search(text))}
        else:
            print(f"跳过 {text}：看不出是哪个抖音账号（给主页链接、分享文字或 MS4w 开头的 sec_uid）", file=sys.stderr)
            continue
        key = json.dumps(creator["params"], sort_keys=True)
        if key not in seen:
            seen.add(key)
            found.append(creator)
    if not found:
        parser.error("没有可用的博主")
    return found


def usd_limit(value):
    if not re.fullmatch(r"(?:\d+\.?\d*|\.\d+)", value):
        raise argparse.ArgumentTypeError("Expected a USD amount")
    return Decimal(value)


def main() -> int:
    parser = argparse.ArgumentParser(description="抖音博主作品导出成 CSV（可另存 JSON）/ Export a Douyin creator's videos to CSV.")
    parser.add_argument("creators", nargs="*", help="博主主页链接、分享文字或 sec_uid，可以给多个")
    parser.add_argument("--file", help="一行一个博主的文本文件")
    parser.add_argument("--pages", type=int, help="每个博主最多拉几页，一页最多 20 条（默认 5）")
    parser.add_argument("--all", action="store_true", help="拉到最后一页（受 --max-spend 限制）")
    parser.add_argument("--since", help="只要这天及以后发布的作品，如 2026-11-01（按 UTC 日期比；拉到更早的就停）")
    parser.add_argument("--max-spend", type=usd_limit, default=Decimal("0.50"), help="整次运行最多花多少美元（默认 0.50）")
    parser.add_argument("--json", action="store_true", help="另存一份接口原样的 JSON")
    parser.add_argument("--out", type=Path, default=Path("out"), help="输出目录（默认 out）")
    parser.add_argument("--dry-run", action="store_true", help="有 Key 也只看计划和花费，不调用")
    parser.add_argument("--resume", action="store_true", help="save and reuse pages in --out from the first run")
    parser.add_argument("--transcribe", action="store_true", help="逐条转写并合并 Markdown，自动续跑，默认翻到末页")
    parser.add_argument("--limit", type=int, help="每个账号最近 N 条，按发布时间排序")
    parser.add_argument("--refresh", action="store_true", help="已完成的转写重新读列表，复用旧逐字稿")
    args = parser.parse_args()
    if args.limit is not None and args.limit < 1:
        parser.error("--limit 至少为 1")
    if args.refresh and not args.transcribe:
        parser.error("--refresh 需要 --transcribe")
    if args.pages is None:
        args.all = args.all or args.transcribe or bool(args.limit)
        args.pages = 5
    args.resume = args.resume or args.transcribe
    if args.pages < 1 or not args.max_spend.is_finite() or args.max_spend <= 0:
        parser.error("--pages 至少 1，--max-spend 要大于 0")
    if args.since and not re.fullmatch(r"\d{4}-\d{2}-\d{2}", args.since):
        parser.error("--since 写成 2026-11-01 这样")
    if args.since:
        try:
            datetime.strptime(args.since, "%Y-%m-%d")
        except ValueError:
            parser.error("--since 日期无效")
    creators = creators_from(args, parser)

    for file in (Path(".env"), HERE / ".env"):  # 当前文件夹的先，再是脚本旁边的
        load_env(file)
    key = os.environ.get("DATAXAPI_API_KEY", "").strip()
    try:
        price, live = pricing(VIDEOS)["price"], True
        if args.transcribe:
            rate = pricing(TRANSCRIPT)
            print(f"作品每页 {usd(price)}，转写每条 {usd(rate['price'])} + 每分钟 {usd(rate['per_minute'])}，"
                  f"首次请求预留 {usd(rate['max_charge'])}，长视频按任务分钟数预留。累计上限 {usd(args.max_spend)}", flush=True)
    except Stop as error:
        if args.transcribe or (key and not args.dry_run):
            print(error, file=sys.stderr)
            return 1
        price, live = FALLBACK_PRICE, False
    if not key or args.dry_run:
        preview(creators, args, price, live, "--dry-run：没有调用收费接口。" if key else "没有设置 DATAXAPI_API_KEY，这次只看计划，没有调用收费接口。")
        return 0

    api = Api(key, args.max_spend, {VIDEOS: price})
    if args.transcribe:
        api.rate = rate
        api.prices[TRANSCRIPT] = rate["max_charge"]
    if args.resume:
        inputs = {k: v for k, v in vars(args).items() if k not in
                  ("out", "max_spend", "json", "pages", "reply_pages", "all", "refresh")}
        for option in ("transcribe", "limit"):
            if not inputs[option]:
                del inputs[option]
        if inputs.get("file"):
            inputs["file"] = Path(args.file).read_text(encoding="utf-8")
        try:
            api.journal = Journal(args.out, [SOURCE, inputs], args.max_spend)
            if args.transcribe:
                db = api.journal.db
                with db:
                    db.execute("CREATE TABLE IF NOT EXISTS batch (generation INTEGER, complete INTEGER)")
                    if not db.execute("SELECT 1 FROM batch").fetchone():
                        db.execute("INSERT INTO batch VALUES (0, 0)")
                    if args.refresh:
                        db.execute("UPDATE batch SET generation=generation+1 WHERE complete=1")
                    db.execute("UPDATE batch SET complete=0")
                    api.generation = db.execute("SELECT generation FROM batch").fetchone()[0]
        except Stop as error:
            parser.error(str(error))
    failed, incomplete = 0, False
    for n, creator in enumerate(creators, 1):
        print(f"[{n}/{len(creators)}] {creator['label']}")
        try:
            rows, raw, stopped = export(api, creator, args)
        except (KeyboardInterrupt, Fatal) as reason:
            print(f"停下：{reason}", file=sys.stderr)
            failed += 1
            break
        if stopped:
            print(f"  没拉完：{stopped}", file=sys.stderr)
            failed += 1
        if rows:
            name = rows[0].get("author_name") or "creator"
            stem = re.sub(r"[^a-zA-Z0-9_-]", "_", str(raw.get("author_id") or f"creator-{n}"))
            if args.transcribe:
                try:
                    paths = transcripts(api, rows, stem, args, raw, stopped)
                    if any(r["transcript_status"] == "这次没取到" for r in rows):
                        incomplete = True
                except (KeyboardInterrupt, Stop, Fatal) as reason:
                    print(f"  已暂停：{reason or '中断'}，使用同一目录续跑", file=sys.stderr)
                    failed += 1
                    break
            else:
                paths = save(stem, rows, raw, args.out, args.json)
            print(f"  {name}：{len(rows)} 条作品，存到 {', '.join(str(p) for p in paths)}")
        if stopped and (args.resume or stopped.startswith("再拉一页")):
            break
    print(f"调用 {len(api.calls)} 次，共扣费 {usd(api.charged)}。")
    if api.journal:
        if args.transcribe and not failed:
            with api.journal.db:
                api.journal.db.execute("UPDATE batch SET complete=1")
        print(f"目录累计（含预留）{usd(api.journal.total)}")
        api.journal.db.close()
    return 1 if failed or incomplete else 0


if __name__ == "__main__":
    sys.exit(main())
