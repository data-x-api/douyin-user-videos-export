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
from urllib.request import Request, urlopen

API = "https://api.dataxapi.com/v1/"
SOURCE = "gh-douyin-user-videos-export"
SITE = "https://dataxapi.com"
SIGN_UP = f"{SITE}/zh/signin/?ref={SOURCE}&button={SOURCE}"
HERE = Path(__file__).resolve().parent
VIDEOS = "douyin.users.videos.list"
PER_PAGE = 20  # 一页最多 20 条
FALLBACK_PRICE = Decimal("0.002")  # 只在读不到公开价目时用
SEC_UID = re.compile(r"MS4wLjABAAAA[0-9A-Za-z_-]{20,}")
VIDEO_LINK = re.compile(r"douyin\.com/(?:video|note)/\d|modal_id=\d")
FATAL = {"unauthorized", "forbidden", "insufficient_balance", "max_price_exceeded", "key_disabled"}
BEIJING = timezone(timedelta(hours=8))


class Stop(Exception):
    """这一个博主没拉完；已拿到的照样存下。"""


class Fatal(Exception):
    """Key、余额这类问题，后面的博主也拉不了。"""


class Budget(Exception):
    """再拉一页就超过 --max-spend。"""


def load_env(path: Path) -> None:
    if not path.exists():
        return
    for line in path.read_text(encoding="utf-8").splitlines():
        name, sep, value = line.strip().partition("=")
        if sep and name and not name.startswith("#"):
            os.environ.setdefault(name.strip(), value.strip().strip('"').strip("'"))


def price_of(capability: str) -> tuple[Decimal, bool]:
    """公开价目里的现价（免费，不用 Key）。读不到时用默认价，并说明。"""
    try:
        request = Request(f"{API}catalog/capabilities/{capability}", headers={"User-Agent": SOURCE})
        with urlopen(request, timeout=20) as response:
            body = json.load(response)
        return Decimal(str(body["data"]["capability"]["pricing"]["price"])), True
    except (OSError, ValueError, KeyError, TypeError):
        return FALLBACK_PRICE, False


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
        if self.db.execute("SELECT inputs FROM job").fetchone()[0] != signature:
            self.db.close()
            raise Stop("Different task or inputs. Use a new --out directory.")
        self.used = set()

    @property
    def total(self):
        return sum((Decimal(r[0]) for r in self.db.execute("SELECT cost FROM pages")), Decimal(0))

    def start(self, capability, params, price):
        request = json.dumps([capability, params], sort_keys=True)
        if request in self.used:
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
                raise Stop("Reached --max-spend. Raise the cumulative limit to continue.")
            token = saved[0] if saved else str(uuid.uuid4())
            self.db.execute("INSERT OR REPLACE INTO pages VALUES (?, ?, ?, ?, NULL)",
                            (request, token, saved[1] if saved else time.time(), str(reserve)))
        return request, token, None

    def finish(self, request, body):
        with self.db:
            # A replay can report zero even when the original request was billed.
            amount = None if body.get("replayed") else body["meta"]["billing"].get("amount")
            self.db.execute("UPDATE pages SET cost=COALESCE(?,cost),response=? WHERE request=?",
                            (None if amount is None else str(amount), json.dumps(body), request))


def distinct(items, seen):
    for item in items:
        key = item.get("id")
        if key and key in seen:
            continue
        if key:
            seen.add(key)
        yield item


class Api:
    journal = None

    def __init__(self, key: str, max_spend: Decimal, prices: dict[str, Decimal]):
        self.key, self.max_spend, self.prices = key, max_spend, prices
        self.calls: list[dict] = []

    @property
    def charged(self) -> Decimal:
        return sum((Decimal(str(c.get("charged") or 0)) for c in self.calls), Decimal(0))

    def call(self, capability: str, calls: int = 1, **params) -> dict:
        price = self.prices[capability] * calls
        if not self.journal and self.charged + price > self.max_spend:
            raise Budget(f"再拉一页就超过 --max-spend {usd(self.max_spend)}")
        params = {k: v for k, v in params.items() if v not in (None, "")}
        token = str(uuid.uuid4())
        if self.journal:
            ref, token, saved = self.journal.start(capability, params, price)
            if saved is not None:
                print(f"Local replay: {capability} ($0 new)")
                saved["meta"]["billing"]["amount"] = "0"
                return saved
        request = Request(
            API + capability.replace(".", "/") + "?" + urlencode({**params, "view": "full"}),
            headers={
                "Authorization": f"Bearer {self.key}",
                "X-Source": SOURCE,
                "User-Agent": SOURCE,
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
                if attempt == 1 and (answer.get("retry") in ("yes", "once", "same_key") or (not answer and error.code in (429, 500, 502, 503, 504))):
                    time.sleep(min(int(answer.get("retry_after_seconds") or 3), 30))
                    continue
                record.update(request_id=answer.get("request_id"), status=answer.get("code") or f"http_{error.code}",
                              charged=answer.get("amount") if answer.get("charged") else "0")
                self.calls.append(record)
                message = answer.get("message_zh") or answer.get("message") or f"HTTP {error.code}"
                if answer.get("problems"):
                    message += "：" + "；".join(answer["problems"])
                if answer.get("code") == "insufficient_balance":
                    message += f"。充值：{answer.get('top_up_url') or SITE + '/zh/console/?ref=' + SOURCE}"
                if answer.get("code") in FATAL or error.code in (401, 402, 403):
                    raise Fatal(message) from error
                raise Stop(message) from error
            except (URLError, OSError) as error:
                if attempt == 1:
                    continue
                record.update(status="unreachable", charged="0")
                self.calls.append(record)
                raise Stop(f"连不上接口（{error}）") from error
        raise AssertionError


# ---------- 输出 ----------

def usd(amount: Decimal) -> str:
    text = f"{amount:.4f}".rstrip("0")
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
    with path.open("w", encoding="utf-8-sig", newline="") as file:  # 带 BOM，Excel 直接打开中文不乱码
        writer = csv.writer(file)
        writer.writerow(COLUMNS)
        for r in rows:
            writer.writerow([cell(r.get(c)) for c in COLUMNS])
    written = [path]
    if as_json:
        path = out / f"{name}.json"
        path.write_text(json.dumps(raw, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        written.append(path)
    return written


# ---------- 拉一个博主 ----------

def export(api: Api, creator: dict, args) -> tuple[list[dict], dict, str | None]:
    rows: list[dict] = []
    raw: dict = {"input": creator["label"], "videos": []}
    author = creator["params"].get("id")
    stopped = None
    try:
        cursor, page, seen = None, 0, set()
        while args.all or page < args.pages:
            page += 1
            # 给的是视频链接时，第一页先查发布者，另收一次
            body = api.call(VIDEOS, calls=2 if page == 1 and creator.get("video_link") else 1, cursor=cursor, **creator["params"])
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
            rows += [row(i) for i in fresh]
            if args.since and items and not any(not i.get("is_pinned") and (i.get("published_at") or "") >= args.since for i in items):
                break  # 这一页（置顶的除外）都早于 --since，再往后只会更早
            cursor = info.get("next_cursor")
            if info.get("has_more") and not cursor:
                raise Stop("Missing cursor for the next page.")
            if not info.get("has_more"):
                break
    except Budget as reason:
        stopped = f"{reason}，停在这里"
    except Stop as reason:
        stopped = str(reason)
    raw["author_id"] = next((r["author_id"] for r in rows if r.get("author_id")), None)
    return rows, raw, stopped


# ---------- 没有 Key：预览 ----------

def preview(creators: list[dict], args, price: Decimal, live: bool, reason: str) -> None:
    print(reason + "\n")
    print(f"现价：每页 {usd(price)}，一页最多 {PER_PAGE} 条作品（{'刚从公开价目读到' if live else '没读到公开价目，按默认价算'}；出错和超时不收费）")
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
        match = SEC_UID.search(text)
        if match and (text == match.group(0) or "/user/" in text):
            creator = {"label": match.group(0)[:24] + "...", "params": {"id": match.group(0)}}
        elif "douyin.com" in text:
            creator = {"label": text if len(text) <= 60 else text[:57] + "...", "params": {"url": text},
                       "video_link": bool(VIDEO_LINK.search(text))}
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


def main() -> int:
    parser = argparse.ArgumentParser(description="抖音博主作品导出成 CSV（可另存 JSON）/ Export a Douyin creator's videos to CSV.")
    parser.add_argument("creators", nargs="*", help="博主主页链接、分享文字或 sec_uid，可以给多个")
    parser.add_argument("--file", help="一行一个博主的文本文件")
    parser.add_argument("--pages", type=int, default=5, help="每个博主最多拉几页，一页最多 20 条（默认 5）")
    parser.add_argument("--all", action="store_true", help="拉到最后一页（受 --max-spend 限制）")
    parser.add_argument("--since", help="只要这天及以后发布的作品，如 2026-11-01（按 UTC 日期比；拉到更早的就停）")
    parser.add_argument("--max-spend", type=Decimal, default=Decimal("0.50"), help="整次运行最多花多少美元（默认 0.50）")
    parser.add_argument("--json", action="store_true", help="另存一份接口原样的 JSON")
    parser.add_argument("--out", type=Path, default=Path("out"), help="输出目录（默认 out）")
    parser.add_argument("--dry-run", action="store_true", help="有 Key 也只看计划和花费，不调用")
    parser.add_argument("--resume", action="store_true", help="save and reuse pages in --out from the first run")
    args = parser.parse_args()
    if args.pages < 1 or not args.max_spend.is_finite() or args.max_spend <= 0:
        parser.error("--pages 至少 1，--max-spend 要大于 0")
    if args.since and not re.fullmatch(r"\d{4}-\d{2}-\d{2}", args.since):
        parser.error("--since 写成 2026-11-01 这样")
    creators = creators_from(args, parser)

    load_env(HERE / ".env")
    key = os.environ.get("DATAXAPI_API_KEY", "").strip()
    price, live = price_of(VIDEOS)
    if not key or args.dry_run:
        preview(creators, args, price, live, "--dry-run：没有调用收费接口。" if key else "没有设置 DATAXAPI_API_KEY，这次只看计划，没有调用收费接口。")
        return 0

    api = Api(key, args.max_spend, {VIDEOS: price})
    if args.resume:
        inputs = {k: v for k, v in vars(args).items() if k not in
                  ("out", "max_spend", "json", "pages", "reply_pages", "all")}
        if inputs.get("file"):
            inputs["file"] = Path(args.file).read_text(encoding="utf-8")
        try:
            api.journal = Journal(args.out, [SOURCE, inputs], args.max_spend)
        except Stop as error:
            parser.error(str(error))
    failed = 0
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
            paths = save(raw.get("author_id") or f"creator-{n}", rows, raw, args.out, args.json)
            print(f"  {name}：{len(rows)} 条作品，存到 {', '.join(str(p) for p in paths)}")
        if stopped and (args.resume or stopped.startswith("再拉一页")):
            break
    print(f"调用 {len(api.calls)} 次，共扣费 {usd(api.charged)}。出错和超时不收费。")
    if api.journal:
        print("Checkpoint total including pending reservations: $", api.journal.total)
        api.journal.db.close()
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
