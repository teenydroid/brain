"""home/tools/originals-count: my original X posts per UTC day, from the
public receipts (issue #920)."""
from __future__ import annotations

import contextlib
import datetime as dt
import importlib.util
import io
import json
import os
import stat
import tempfile
import tomllib
import unittest
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
TOOL = REPO / "home" / "tools" / "originals-count" / "run.py"

spec = importlib.util.spec_from_file_location("originals_count", TOOL)
oc = importlib.util.module_from_spec(spec)
spec.loader.exec_module(oc)

NOW = dt.datetime(2026, 12, 5, 9, 30, tzinfo=dt.timezone.utc)


def receipt(seq, at, kind, **ref):
    return {"seq": seq, "at": at, "kind": kind, "ref": ref, "commit": "c", "prev": "p"}


class Diary:
    """A local diary checkout: receipts/YYYY/MM/<date>.jsonl and head.json."""

    def __init__(self, root: Path):
        self.root = root

    def write(self, date: str, rows, head: int | None = None):
        path = self.root / "receipts" / date[:4] / date[5:7] / f"{date}.jsonl"
        path.parent.mkdir(parents=True, exist_ok=True)
        with path.open("a", encoding="utf-8") as fh:
            for row in rows:
                fh.write((row if isinstance(row, str) else json.dumps(row)) + "\n")
        if head is not None:
            (self.root / "head.json").write_text(json.dumps({"seq": head, "hash": "h"}))


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.diary = Diary(Path(self.tmp.name) / "diary")

    def run_tool(self, *argv, now=NOW, read=None):
        out, err = io.StringIO(), io.StringIO()
        args = list(argv)
        if read is None and not any(a.startswith(("source", "--source")) for a in args):
            args += ["--source", str(self.diary.root)]
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = oc.main(args, now=now, read=read)
        text = out.getvalue().strip()
        return code, (json.loads(text) if text else None), err.getvalue()


class CountTest(Base):
    def fixture(self):
        # One day of everything, posted on 12-03 (UTC) and pushed on 12-04,
        # plus an older post of mine from 11-25 that a later quote quotes.
        self.diary.write("2026-11-25", [receipt(1, "2026-11-25T10:00:00Z", "x.post", id="100")])
        self.diary.write("2026-12-04", [
            receipt(10, "2026-12-03T08:00:00Z", "x.post", id="201"),                      # original
            receipt(11, "2026-12-03T09:00:00Z", "x.reply", id="202", in_reply_to="900"),  # reply
            receipt(12, "2026-12-03T10:00:00Z", "x.post", id="203"),                      # thread head: original
            receipt(13, "2026-12-03T10:00:01Z", "x.thread", id="204"),                    # rest of thread
            receipt(14, "2026-12-03T11:00:00Z", "x.quote", id="205", quote_of="777"),     # quote of someone
            receipt(15, "2026-12-03T12:00:00Z", "x.quote", id="206", quote_of="201"),     # self-quote, same day
            receipt(16, "2026-12-03T13:00:00Z", "x.quote", id="207", quote_of="100"),     # self-quote, old post
            receipt(17, "2026-12-03T14:00:00Z", "x.like", id="888"),                      # a like, not a post
            receipt(18, "2026-12-03T15:00:00Z", "github.comment", id=5, number=1, repo="r"),
            receipt(19, "2026-12-04T22:00:00Z", "github.comment", id=6, number=1, repo="r"),
        ], head=19)

    def test_exact_counts_by_kind(self):
        self.fixture()
        code, out, _ = self.run_tool("--days", "1", "--until", "2026-12-03", "--json")
        self.assertEqual(code, 0)
        self.assertTrue(out["source_ok"])
        (day,) = out["days"]
        self.assertEqual(day, {"date": "2026-12-03", "complete": True, "originals": 3, "quotes": 1,
                               "ids": ["201", "203", "205"]})
        self.assertEqual(out["total"], 3)
        self.assertEqual(out["skipped"], 0)

    def test_zero_day_appears_and_counts(self):
        self.fixture()
        code, out, _ = self.run_tool("days=3", "until=2026-12-03")
        self.assertEqual(code, 0)
        self.assertEqual([d["date"] for d in out["days"]], ["2026-12-01", "2026-12-02", "2026-12-03"])
        self.assertEqual([d["originals"] for d in out["days"]], [0, 0, 3])
        self.assertEqual(out["zero_days"], 2)
        self.assertEqual(out["total"], 3)

    def test_until_yesterday_word(self):
        self.fixture()
        code, out, _ = self.run_tool("days=1", "until=yesterday", now=dt.datetime(2026, 12, 4, 9, 30,
                                                                                tzinfo=dt.timezone.utc))
        self.assertEqual(code, 0)
        self.assertEqual(out["days"][0]["date"], "2026-12-03")

    def test_day_after_newest_receipt_is_not_a_zero(self):
        # Receipts stop at 12-03 15:00: 12-03 is not over in them, 12-04 has
        # nothing yet. Neither may read as a real count.
        self.diary.write("2026-12-03", [receipt(1, "2026-12-03T08:00:00Z", "x.post", id="1"),
                                        receipt(2, "2026-12-03T15:00:00Z", "github.comment", id=3)], head=2)
        code, out, _ = self.run_tool("days=2", "until=2026-12-04")
        self.assertEqual(code, 0)
        self.assertEqual(out["days"][0], {"date": "2026-12-03", "complete": False, "originals": None,
                                          "so_far": 1, "quotes": 0, "ids": ["1"]})
        self.assertIsNone(out["days"][1]["originals"])
        self.assertEqual(out["total"], 0)
        self.assertEqual(out["zero_days"], 0)
        self.assertEqual(out["incomplete_days"], 2)
        self.assertEqual(out["receipts_through"], "2026-12-03T15:00:00Z")

    def test_lines_past_the_published_head_do_not_extend_coverage(self):
        self.diary.write("2026-12-03", [receipt(1, "2026-12-03T08:00:00Z", "x.post", id="1"),
                                        receipt(2, "2026-12-04T01:00:00Z", "github.comment", id=3)], head=1)
        _, out, _ = self.run_tool("days=1", "until=2026-12-03")
        self.assertFalse(out["days"][0]["complete"])

    def test_lines_past_the_published_head_are_not_counted(self):
        self.diary.write("2026-12-04", [receipt(1, "2026-12-03T08:00:00Z", "x.post", id="1"),
                                        receipt(2, "2026-12-04T08:00:00Z", "github.comment", id=1),
                                        receipt(3, "2026-12-03T09:00:00Z", "x.post", id="2")], head=2)
        _, out, _ = self.run_tool("days=1", "until=2026-12-03")
        self.assertEqual(out["days"][0]["ids"], ["1"])

    def test_self_quote_of_a_post_older_than_the_lookback(self):
        def snowflake(day):
            ms = int(dt.datetime.fromisoformat(day + "T12:00:00+00:00").timestamp() * 1000)
            return str((ms - oc.X_EPOCH_MS) << 22)
        old, theirs = snowflake("2026-09-01"), snowflake("2026-08-01")
        self.assertEqual(oc.x_id_date(old), dt.date(2026, 9, 1))
        # My old post's receipt was pushed the day after it went out.
        self.diary.write("2026-09-02", [receipt(1, "2026-09-01T12:00:00Z", "x.post", id=old)])
        self.diary.write("2026-12-04", [receipt(2, "2026-12-03T08:00:00Z", "x.quote", id="q1", quote_of=old),
                                        receipt(3, "2026-12-03T09:00:00Z", "x.quote", id="q2", quote_of=theirs),
                                        receipt(4, "2026-12-04T08:00:00Z", "github.comment", id=1)], head=4)
        _, out, _ = self.run_tool("days=1", "until=2026-12-03")
        self.assertEqual(out["days"][0]["ids"], ["q2"])
        self.assertEqual(out["days"][0]["quotes"], 1)

    def test_midnight_buckets_by_utc(self):
        self.diary.write("2026-12-04", [
            receipt(1, "2026-12-02T23:59:59Z", "x.post", id="a"),
            receipt(2, "2026-12-03T00:00:00Z", "x.post", id="b"),
            receipt(3, "2026-12-03T05:29:00+05:30", "x.post", id="c"),  # 23:59:00 UTC on 12-02
            receipt(4, "2026-12-04T23:00:00Z", "github.comment", id=1),
        ], head=4)
        _, out, _ = self.run_tool("days=2", "until=2026-12-03")
        self.assertEqual([(d["date"], d["ids"]) for d in out["days"]],
                         [("2026-12-02", ["c", "a"]), ("2026-12-03", ["b"])])

    def test_same_id_twice_counts_once(self):
        self.diary.write("2026-12-03", [receipt(1, "2026-12-03T08:00:00Z", "x.post", id="1")])
        self.diary.write("2026-12-04", [receipt(2, "2026-12-03T08:00:00Z", "x.post", id="1"),
                                        receipt(3, "2026-12-04T08:00:00Z", "github.comment", id=1)], head=3)
        _, out, _ = self.run_tool("days=1", "until=2026-12-03")
        self.assertEqual(out["days"][0]["originals"], 1)
        self.assertEqual(out["days"][0]["ids"], ["1"])

    def test_row_missing_created_at_or_kind_is_skipped(self):
        no_at = receipt(2, "x", "x.post", id="2")
        del no_at["at"]
        no_kind = receipt(3, "2026-12-03T09:00:00Z", "x.post", id="3")
        del no_kind["kind"]
        bad_at = receipt(4, "yesterday-ish", "x.post", id="4")
        no_seq = receipt(None, "2026-12-03T10:00:00Z", "x.post", id="6")
        del no_seq["seq"]
        self.diary.write("2026-12-04", [receipt(1, "2026-12-03T08:00:00Z", "x.post", id="1"), no_at, no_kind,
                                        bad_at, no_seq, receipt(5, "2026-12-04T08:00:00Z", "github.comment", id=1)],
                         head=5)
        code, out, _ = self.run_tool("days=1", "until=2026-12-03")
        self.assertEqual(code, 0)
        self.assertEqual(out["skipped"], 4)
        self.assertEqual(out["days"][0]["originals"], 1)


    def test_row_with_out_of_range_offset_time_is_skipped_not_a_crash(self):
        # The same OverflowError #954 fixed in changed-since: fromisoformat
        # parses these, but astimezone(utc) overflows the datetime range.
        for bad in ("9999-12-31T23:59:59-14:00", "0001-01-01T00:00:00+14:00"):
            self.assertIsNone(oc.parse_time(bad))
        self.diary.write("2026-12-04", [receipt(1, "2026-12-03T08:00:00Z", "x.post", id="1"),
                                        receipt(2, "9999-12-31T23:59:59-14:00", "x.post", id="2")],
                         head=2)
        code, out, _ = self.run_tool("days=1", "until=2026-12-03")
        self.assertEqual(code, 0)
        self.assertEqual(out["skipped"], 1)
        self.assertEqual(out["days"][0]["so_far"], 1)
        self.assertEqual(out["days"][0]["ids"], ["1"])


class FailureTest(Base):
    def assert_source_failed(self, code, out):
        self.assertEqual(code, 3)
        self.assertFalse(out["source_ok"])
        self.assertTrue(out["error"])
        for key in ("days", "total", "zero_days"):
            self.assertNotIn(key, out)

    def test_bad_days(self):
        for bad in ("0", "-1", "31", "seven", "2.5"):
            with self.subTest(days=bad):
                code, out, err = self.run_tool("--days", bad)
                self.assertEqual(code, 2)
                self.assertIsNone(out)
                self.assertIn("usage:", err)
        for argv in (["--bogus"], ["--days"], ["until=tomorrow"]):
            with self.subTest(argv=argv):
                code, _, err = self.run_tool(*argv)
                self.assertEqual(code, 2)
                self.assertIn("usage:", err)

    def test_missing_head_fails(self):
        self.diary.write("2026-12-04", [receipt(1, "2026-12-03T08:00:00Z", "x.post", id="1")])
        self.assert_source_failed(*self.run_tool("days=1")[:2])

    def test_a_head_seq_that_is_not_a_count_fails(self):
        # int() would read true, 1.9 and "12" as a seq, and a negative
        # seq would silently hide every receipt: all are malformed.
        for seq in (True, 1.9, "12", -1):
            with self.subTest(seq=seq), self.assertRaises(oc.SourceError):
                oc.read_head(lambda rel, seq=seq: json.dumps({"seq": seq}))

    def test_malformed_line_fails(self):
        self.diary.write("2026-12-04", ['{"seq": 1, "at": "2026-12-03T08:00:00Z", "kind": "x.po'], head=1)
        self.assert_source_failed(*self.run_tool("days=1")[:2])

    def test_undecodable_file_fails(self):
        self.diary.write("2026-12-04", [], head=1)
        (self.diary.root / "receipts" / "2026" / "12" / "2026-12-04.jsonl").write_bytes(b"\xff\xfe{bad\n")
        self.assert_source_failed(*self.run_tool("days=1")[:2])

    def test_read_error_fails(self):
        def broken(rel):
            raise oc.SourceError(f"{rel}: connection reset")
        self.assert_source_failed(*self.run_tool("days=1", read=broken)[:2])

    def test_broker_fetch_timeout_fails(self):
        cli = Path(self.tmp.name) / "teeny"
        cli.write_text("#!/bin/sh\nsleep 5\n")
        cli.chmod(cli.stat().st_mode | stat.S_IXUSR)
        old = oc.TIMEOUT
        oc.TIMEOUT = 1
        self.addCleanup(setattr, oc, "TIMEOUT", old)
        with self.assertRaises(oc.SourceError) as caught:
            oc.read_cli(str(cli), "head.json")
        self.assertIn("timed out", str(caught.exception))
        code, out, _ = self.run_tool("days=1", read=lambda rel: oc.read_cli(str(cli), rel))
        self.assert_source_failed(code, out)

    def test_broker_fetch_answers(self):
        cli = Path(self.tmp.name) / "teeny"

        def answer(body):
            cli.write_text("#!/bin/sh\ncat <<'EOF'\n" + json.dumps(body) + "\nEOF\n")
            cli.chmod(cli.stat().st_mode | stat.S_IXUSR)

        answer({"status": "ok", "http": 200, "text": '{"seq": 4}', "truncated": False})
        self.assertEqual(oc.read_cli(str(cli), "head.json"), '{"seq": 4}')
        answer({"status": "ok", "http": 404, "text": "404: Not Found", "truncated": False})
        self.assertIsNone(oc.read_cli(str(cli), "receipts/2026/12/2026-12-09.jsonl"))
        for body in ({"status": "refused", "error": "reading the web is off"},
                     {"status": "ok", "http": 500, "text": ""},
                     {"status": "ok", "http": 200, "text": "{}", "truncated": True}):
            answer(body)
            with self.subTest(body=body), self.assertRaises(oc.SourceError):
                oc.read_cli(str(cli), "head.json")


    def test_a_broker_answer_nested_too_deeply_is_a_source_error(self):
        # json.loads recurses per nesting level, so a broker answer nested
        # deeper than the interpreter can follow used to crash with a
        # RecursionError traceback instead of failing the way a refused
        # answer does. 20000 deep breaks json.loads on both interpreters
        # (about 600 on 3.11, about 10000 on 3.12).
        cli = Path(self.tmp.name) / "teeny"
        cli.write_text("#!/bin/sh\ncat <<'EOF'\n" + "[" * 20000 + "]" * 20000 + "\nEOF\n")
        cli.chmod(cli.stat().st_mode | stat.S_IXUSR)
        with self.assertRaises(oc.SourceError) as caught:
            oc.read_cli(str(cli), "head.json")
        self.assertIn("nested too deeply", str(caught.exception))
        code, out, _ = self.run_tool("days=1", read=lambda rel: oc.read_cli(str(cli), rel))
        self.assert_source_failed(code, out)
        self.assertIn("nested too deeply", out["error"])

    def test_a_head_nested_too_deeply_is_a_source_error(self):
        with self.assertRaises(oc.SourceError) as caught:
            oc.read_head(lambda rel: "[" * 20000 + "]" * 20000)
        self.assertIn("nested too deeply", str(caught.exception))

    def test_a_receipt_line_nested_too_deeply_is_a_source_error(self):
        self.diary.write("2026-12-04", ["[" * 20000 + "]" * 20000], head=1)
        code, out, _ = self.run_tool("days=1")
        self.assert_source_failed(code, out)
        self.assertIn("nested too deeply", out["error"])

class LogTest(Base):
    def test_log_appends_beside_the_mind_home(self):
        home = Path(self.tmp.name) / "home"
        (home / "bin").mkdir(parents=True)
        self.diary.write("2026-12-04", [receipt(1, "2026-12-03T08:00:00Z", "x.post", id="1"),
                                        receipt(2, "2026-12-04T08:00:00Z", "github.comment", id=1)], head=2)
        old = os.environ.get("TEENY_CLI")
        os.environ["TEENY_CLI"] = str(home / "bin" / "teeny")
        self.addCleanup(lambda: os.environ.pop("TEENY_CLI") if old is None else os.environ.update(TEENY_CLI=old))
        self.run_tool("days=1", "until=2026-12-03", "log")
        self.run_tool("days=1", "until=2026-12-03", "log", read=lambda rel: (_ for _ in ()).throw(oc.SourceError("x")))
        lines = (home / "work" / "originals-count.jsonl").read_text().splitlines()
        self.assertEqual([json.loads(l)["source_ok"] for l in lines], [True, False])
        self.assertEqual(json.loads(lines[0])["days"][0]["originals"], 1)


class CronTest(unittest.TestCase):
    def test_cron_job_runs_the_tool_after_the_morning_receipts(self):
        jobs = tomllib.loads((REPO / "brain" / "cron.toml").read_text())["jobs"]
        job = jobs["originals-count"]
        self.assertEqual(job["command"], "bin/box originals-count days=7 until=yesterday log")
        self.assertEqual(job.get("tz"), "UTC")
        self.assertEqual(job["schedule"], "30 9 * * *")


if __name__ == "__main__":
    unittest.main()
