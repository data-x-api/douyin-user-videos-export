"""Exercise the real CLI against synthetic DataXAPI envelopes."""
import csv
import io
import json
import sys
import tempfile
import unittest
from contextlib import redirect_stdout, redirect_stderr
from pathlib import Path
from unittest.mock import patch
from urllib.parse import parse_qs, urlsplit

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import dy_user_videos as app

UID = "MS4wLjABAAAA" + "z" * 30
JOB = "tr_012_abcdefghijklmnopqrst"


def video(key, date="2026-12-21", pinned=False):
    return {"id": key, "author": {"id": UID}, "published_at": date + "T00:00:00Z",
            "is_pinned": pinned, "text": "简介" + key, "url": "https://www.douyin.com/video/" + key}


def page(*videos, cursor=None):
    return {"data": {"items": videos}, "page": {"has_more": bool(cursor), "next_cursor": cursor}}


def speech(key, text="口播"):
    return {"data": {"item": {"status": "done", "post_id": key, "text": text}}}


def processing():
    return {"data": {"item": {"status": "processing", "post_id": "1", "job": JOB, "retry_after_seconds": 8}}}


class Transcripts(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.out = Path(folder.name)
        self.sent, self.answers = [], []
        self.console = io.StringIO()

    def request(self, req, timeout):
        if "/catalog/" in req.full_url:
            pricing = {"price": "0.002", "max_charge": "0.021", "per_minute": "0.0038"}
            return io.BytesIO(json.dumps({"data": {"capability": {"pricing": pricing}}}).encode())
        self.assertEqual(req.get_header("X-source"), app.SOURCE)
        self.assertTrue(req.get_header("Idempotency-key"))
        self.sent.append(req)
        reply = self.answers.pop(0)
        if isinstance(reply, BaseException):
            raise reply
        if isinstance(reply, str):
            body = json.dumps({"why": reply, "code": "not_found", "charged": False}).encode()
            raise app.HTTPError("u", 404, "", {}, io.BytesIO(body))
        amount = {"processing": "0", "done": "0.0058"}.get(reply["data"].get("item", {}).get("status"), "0.002")
        reply["meta"] = {"billing": {"amount": amount}}
        return io.BytesIO(json.dumps(reply).encode())

    def execute(self, cap, *options):
        cmd = ["dy_user_videos.py", "https://www.douyin.com/user/" + UID, "--transcribe",
               "--max-spend", cap, "--out", str(self.out), *options]
        with patch.object(app, "urlopen", self.request), patch.object(app.time, "sleep"), \
                patch.dict("os.environ", {"DATAXAPI_API_KEY": "not-a-real-key"}), patch.object(sys, "argv", cmd), \
                redirect_stdout(self.console), redirect_stderr(self.console):
            return app.main()

    def rows(self):
        with (self.out / (UID + ".csv")).open(encoding="utf-8-sig") as f:
            return list(csv.DictReader(f))

    def test_budget_resume_then_refresh(self):
        self.answers = [page(video("1"), video("2")), speech("1"), speech("2"),
                        page(video("3"), video("1"), video("2")), speech("3")]
        self.assertEqual(self.execute(".023"), 1)
        self.assertEqual([r["transcript_status"] for r in self.rows()], ["已转写", "待转写"])
        self.assertEqual(self.execute(".10"), 0)
        self.assertEqual(self.execute(".10"), 0)
        self.assertEqual(len(self.sent), 3)
        self.assertEqual(self.execute(".10", "--refresh"), 0)
        self.assertEqual(len(self.sent), 5)
        self.assertEqual(len(self.rows()), 3)
        self.assertEqual(self.rows()[0]["text"], "简介3")
        md = (self.out / UID / "all.md").read_text()
        self.assertNotIn("简介", md)
        self.assertEqual(md.count("\n口播\n"), 3)

    def test_long_job_reserves_minutes_reuses_uncertain_token_and_polls_again(self):
        self.answers = [page(video("1")), processing(), KeyboardInterrupt(), processing(), speech("1")]
        self.assertEqual(self.execute(".03"), 1)
        self.assertEqual(len(self.sent), 2)
        self.assertEqual(self.execute(".06"), 1)
        self.assertEqual(self.execute(".06"), 0)
        self.assertEqual(self.execute(".06"), 0)
        self.assertEqual(len(self.sent), 5)
        for req in self.sent[2:]:
            self.assertEqual(parse_qs(urlsplit(req.full_url).query)["job"], [JOB])
            self.assertEqual(req.get_header("X-max-price"), "0.0476")
        keys = [r.get_header("Idempotency-key") for r in self.sent]
        self.assertEqual(keys[2], keys[3])
        self.assertNotEqual(keys[3], keys[4])

    def test_silent_private_and_missing_are_distinct(self):
        self.answers = [page(video("1"), video("2"), video("3"), video("4")),
                        "no_speech", "self_only", "no_video", speech("4")]
        for _ in range(2):
            self.assertEqual(self.execute(".10"), 0)
        self.assertEqual([r["transcript_status"] for r in self.rows()],
                         ["未识别到人声", "无法获取（self_only）", "非视频作品", "已转写"])
        self.assertTrue(all((self.out / r["transcript_file"]).is_file() for r in self.rows()))
        self.assertEqual(len(self.sent), 5)

    def test_recent_excludes_old_pinned_and_deduplicates_overlapping_pages(self):
        self.answers = [page(video("9", "2026-11-01", True), video("1"), cursor="a"),
                        page(video("1"), video("2"), video("3", "2026-12-01"), cursor="b"), speech("1"), speech("2")]
        self.assertEqual(self.execute(".10", "--since", "2026-12-20", "--limit", "2"), 0)
        self.assertEqual([r["video_id"] for r in self.rows()], ["1", "2"])

    def test_dry_run_and_small_cap(self):
        self.assertEqual(self.execute(".10", "--dry-run"), 0)
        self.assertEqual(self.execute(".001"), 1)
        self.assertFalse(self.sent)

    def test_old_pinned_is_not_the_latest_and_longer_than_supported_is_marked(self):
        old = video("old", "2026-01-01", True)
        long = dict(video("long"), ext={"duration": 7300})
        self.answers = [page(old, long, cursor="next")]
        self.assertEqual(self.execute(".03", "--limit", "1"), 0)
        self.assertEqual(self.rows()[0]["video_id"], "long")
        self.assertEqual(self.rows()[0]["transcript_status"], "超过转写时长上限")
        self.assertEqual(len(self.sent), 1)

    def test_list_cursor_expires_without_losing_transcript_cache(self):
        expired = app.HTTPError("u", 410, "", {}, io.BytesIO(b'{"code":"cursor_expired","charged":false}'))
        self.answers = [page(video("1")), speech("1"), page(video("2"), cursor="old"), expired,
                        page(video("2"), video("1")), speech("2")]
        self.assertEqual(self.execute(".10"), 0)
        self.assertEqual(self.execute(".10", "--refresh"), 1)
        self.assertEqual(self.rows()[0]["video_id"], "1")
        self.assertIn("口播", (self.out / UID / "all.md").read_text())
        self.assertTrue((self.out / UID / "all.partial.md").is_file())
        self.assertEqual(self.execute(".10"), 0)
        self.assertEqual([r["transcript_status"] for r in self.rows()], ["已转写", "已转写"])
        self.assertEqual(len(self.sent), 6)

    def temporary(self, code="temporary", status=502):
        response = json.dumps({"code": code, "charged": False, "retry": "no"}).encode()
        return app.HTTPError("u", status, "", {}, io.BytesIO(response))

    def test_skip_failed_video_prefer_it_next_run_and_release_hold(self):
        self.answers = [page(video("1"), video("2"), video("3")), self.temporary(), speech("2"), speech("1"), speech("3")]
        self.assertEqual(self.execute(".023"), 1)
        self.assertEqual([r["transcript_status"] for r in self.rows()], ["这次没取到", "已转写", "待转写"])
        self.assertIn("原命令重跑", self.console.getvalue())
        self.assertEqual(self.execute(".10"), 0)
        self.assertEqual([parse_qs(urlsplit(r.full_url).query)["id"][0] for r in self.sent[1:]], ["1", "2", "1", "3"])
        self.assertNotEqual(self.sent[1].get_header("Idempotency-key"), self.sent[3].get_header("Idempotency-key"))

    def test_three_consecutive_failures_stop_and_resume(self):
        self.answers = [page(*(video(str(n)) for n in range(4))), *[self.temporary() for _ in range(3)],
                        *[speech(str(n)) for n in range(4)]]
        self.assertEqual(self.execute(".10"), 1)
        self.assertEqual(len(self.sent), 4)
        self.assertIn("连续 3 条", self.console.getvalue())
        self.assertEqual(self.execute(".10"), 0)
        self.assertEqual(len(self.sent), 8)

    def test_account_limit_stops_without_a_retry_or_hold(self):
        self.answers = [page(video("1"), video("2")), self.temporary("cost_cap_exceeded", 429)]
        self.assertEqual(self.execute(".10"), 1)
        self.assertEqual(len(self.sent), 2)
        self.assertIn("目录累计（含预留）$0.002", self.console.getvalue())
        self.assertEqual(self.rows()[0]["transcript_status"], "待转写")

    def test_failed_job_poll_reuses_job_and_keeps_output_order(self):
        self.answers = [page(video("2"), video("1"), video("3")), speech("2", "second"), processing(),
                        self.temporary(), speech("3", "third"), speech("1", "first")]
        self.assertEqual(self.execute(".10"), 1)
        self.assertEqual(self.execute(".10"), 0)
        self.assertIn("job=" + JOB, self.sent[-1].full_url)
        self.assertEqual(len(self.sent), 6)
        md = (self.out / UID / "all.md").read_text()
        self.assertLess(md.index("second"), md.index("first"))
        self.assertLess(md.index("first"), md.index("third"))

    def test_persistent_miss_does_not_prevent_refresh(self):
        self.answers = [page(video("1"), video("2")), self.temporary(), speech("2"),
                        page(video("3"), video("1"), video("2")), self.temporary(), speech("3")]
        self.assertEqual(self.execute(".10"), 1)
        self.assertEqual(self.execute(".10", "--refresh"), 1)
        self.assertEqual([r["transcript_status"] for r in self.rows()], ["已转写", "这次没取到", "已转写"])
        self.assertEqual(len(self.sent), 6)
        self.assertIn("id=1", self.sent[4].full_url)

    def test_network_failure_keeps_same_key_and_retries_only_missing_video(self):
        self.answers = [page(video("1"), video("2")), OSError("offline"), OSError("offline"),
                        speech("2"), speech("1")]
        self.assertEqual(self.execute(".05"), 1)
        self.assertEqual(self.execute(".05"), 0)
        self.assertEqual(len(self.sent), 5)
        keys = [r.get_header("Idempotency-key") for r in self.sent]
        self.assertEqual(keys[1], keys[2])
        self.assertEqual(keys[1], keys[4])
