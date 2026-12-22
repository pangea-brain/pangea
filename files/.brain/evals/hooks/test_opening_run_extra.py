"""Extra tests for opening_run.py: boundaries and refusal shapes."""
from __future__ import annotations

import contextlib
import datetime as dt
import importlib.util
import io
import json
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

BRAIN = Path(__file__).resolve().parents[3]


def load(rel: str, name: str):
    spec = importlib.util.spec_from_file_location(name, BRAIN / rel)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


op = load(".claude/skills/daily-journal/scripts/opening_run.py", "opening_run_extra_under_test")


class OpeningRunBoundaryTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()
        self.cfg = {"timezone": "Europe/Rome", "paths": {"journal": "journal/", "runtime": "rt"}}
        self.ends = []
        self.state = {"consume": {"ok": True, "record": {"event": "open"}}, "complete-open": {"ok": True}}

    def fake(self, script, args, end):
        self.ends.append((Path(script).stem, end, time.monotonic()))
        if Path(script).stem == "journal_state":
            return self.state[args[0]]
        return {}

    def page(self, date, text):
        p = self.root / f"journal/{date[:4]}/{date[5:7]}/{date}.md"
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(text, encoding="utf-8")

    def raw(self, *argv):
        buf = io.StringIO()
        with mock.patch.object(op, "ROOT", self.root), mock.patch.object(op, "call", self.fake), \
                mock.patch.object(op, "load_config", lambda _r: self.cfg), contextlib.redirect_stdout(buf):
            code = op.main(list(argv) or ["id-1"])
        return code, buf.getvalue()

    def test_deadlines_are_in_the_future(self):
        self.raw()
        self.assertTrue(self.ends)
        for name, end, asked_at in self.ends:
            self.assertGreater(end, asked_at - 1, name)  # a deadline in the past would give no script any time
        scans = [e - t for n, e, t in self.ends if n != "journal_state"]
        self.assertTrue(all(x > 30 for x in scans), scans)
        states = [e - t for n, e, t in self.ends if n == "journal_state"]
        self.assertTrue(all(x > 5 for x in states), states)

    def test_refusals_and_superseded_shapes(self):
        self.state["consume"] = {"ok": False, "refused": "expired"}
        code, out = self.raw()
        res = json.loads(out)
        self.assertEqual((code, res["ok"], res["nothing_to_report"], res["completed"]), (1, False, False, False))
        self.state["consume"] = {"ok": True, "superseded_by": "id-2"}
        code, out = self.raw()
        res = json.loads(out)
        self.assertEqual((code, res["ok"], res["nothing_to_report"], res["superseded_by"]), (0, True, True, "id-2"))

    def test_output_keeps_non_ascii_and_is_indented(self):
        self.cfg["journal"] = {"opening_checks": "è.md"}
        (self.root / "è.md").write_text("x")
        _code, out = self.raw()
        self.assertIn("è.md", out)
        self.assertNotIn("\\u00e8", out)
        self.assertTrue(out.startswith('{\n "ok"'), out[:20])

    def test_open_items_of_a_missing_file_is_an_empty_list(self):
        self.assertEqual(op.open_items(self.root / "nope.md"), [])

    def test_a_broken_state_call_is_a_refusal_with_the_reason(self):
        with mock.patch.object(op, "call", side_effect=ValueError("boom")):
            self.assertEqual(op.state("consume", "x"), {"ok": False, "refused": "boom"})

    def test_detail_lines_boundary(self):
        for n, want in ((12, 12), (13, 13), (14, 13)):
            text = "## Open questions\n\n" + "".join(f"- q{i}\n" for i in range(n))
            got = op.left_open(text)["open_questions"]
            self.assertEqual(len(got), want, n)
        self.assertEqual(op.left_open("## Open questions\n\n" + "".join(f"- q{i}\n" for i in range(13)))
                         ["open_questions"][-1], "... 1 more lines in the page")
        self.assertFalse(any("more lines" in x for x in op.left_open(
            "## Open questions\n\n" + "".join(f"- q{i}\n" for i in range(12)))["open_questions"]))

    def test_last_pages_takes_seven_days_before_today_and_today_once(self):
        for day in range(1, 10):
            self.page(f"2020-01-{day:02d}", f"<d{day}>")
        self.page("2020-01-10", "<today>")
        now = mock.Mock(return_value=dt.datetime(2020, 1, 10, 9, 0))
        with mock.patch.object(op, "ROOT", self.root), mock.patch.object(op, "now_local", now):
            rel, last, pages = op.last_pages(self.cfg)
        self.assertEqual(rel, "journal/2020/01/2020-01-09.md")
        self.assertEqual(last, "<d9>")
        self.assertEqual(pages, "".join(f"<d{d}>" for d in range(3, 10)) + "<today>")

    def test_call_failure_messages(self):
        d = self.root / ".claude/skills/s/scripts"
        d.mkdir(parents=True)
        (d / "silent_fail.py").write_text("import sys; sys.exit(4)")
        (d / "notok.py").write_text("print('{\"ok\": false}')")
        (d / "long.py").write_text("print('{\"error\": \"' + 'e' * 400 + '\"}')")
        (d / "longtext.py").write_text("print('t' * 500)")

        def call(name):
            return op.call(f"s/scripts/{name}.py", [], time.monotonic() + 20)
        with mock.patch.object(op, "ROOT", self.root):
            with self.assertRaises(ValueError) as c:
                call("notok")
            self.assertEqual(str(c.exception), "ok: false, exit 0")
            with self.assertRaises(ValueError) as c:
                call("silent_fail")
            self.assertEqual(str(c.exception), "exit 4: no output")
            with self.assertRaises(ValueError) as c:
                call("long")
            self.assertEqual(str(c.exception), "e" * 300)
            with self.assertRaises(ValueError) as c:
                call("longtext")
            self.assertEqual(str(c.exception), "exit 0: " + "t" * 300)


if __name__ == "__main__":
    unittest.main()
