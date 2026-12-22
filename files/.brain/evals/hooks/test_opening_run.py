"""Tests for opening_run.py (the opening in one command) and brain_lint's description caps. Shipped in the kernel.

Run from the brain root: python3 -m unittest discover -s .brain/evals/hooks -p "test_opening_run.py"
Synthetic data only.
"""
from __future__ import annotations

import contextlib
import importlib.util
import io
import json
import sys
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


op = load(".claude/skills/daily-journal/scripts/opening_run.py", "opening_run_under_test")
sys.path.insert(0, str(BRAIN / ".claude/skills/brain-lint/scripts"))
import brain_lint  # noqa: E402

CLEAN = {"upkeep_scan": {"due": [], "broken": []}, "storage_scan": {"low_space": False, "stale": []},
         "log_trim": {"ok": True, "audit_files_removed": 0}, "compute_profile": {"remeasured": False},
         "golden_results": {"due": False}, "memory_lint": {"errors": [], "warnings": []},
         "night_consolidate": {"mode": "live", "failures": 0}}


class OpeningRunTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()
        self.cfg = {"timezone": "Europe/Rome", "night": {"mode": "live"},
                    "paths": {"journal": "journal/", "runtime": "rt"}}
        self.out = {k: dict(v) for k, v in CLEAN.items()}
        self.state = {"consume": {"ok": True, "record": {"event": "open"}}, "complete-open": {"ok": True}}
        self.asked = []

    def fake(self, script, args, _end):
        name = Path(script).stem
        self.asked.append(" ".join([name, *args[:1]]) if name == "journal_state" else name)
        got = self.state[args[0]] if name == "journal_state" else self.out[name]
        if isinstance(got, Exception):
            raise got
        return got

    def page(self, date, text):
        p = self.root / f"journal/{date[:4]}/{date[5:7]}/{date}.md"
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(text, encoding="utf-8")

    def run_it(self, *argv):
        buf = io.StringIO()
        with mock.patch.object(op, "ROOT", self.root), mock.patch.object(op, "call", self.fake), \
                mock.patch.object(op, "load_config", lambda _r: self.cfg), contextlib.redirect_stdout(buf):
            code = op.main(list(argv) or ["id-1"])
        return code, json.loads(buf.getvalue())

    def sources(self, res):
        return [f["source"] for f in res["findings"]]

    def test_a_quiet_day_has_nothing_to_report(self):
        code, res = self.run_it()
        self.assertEqual((code, res["ok"], res["completed"], res["nothing_to_report"]), (0, True, True, True), res)
        self.assertEqual(sorted(self.asked), sorted([*CLEAN, "journal_state consume", "journal_state complete-open"]))

    def test_a_foreign_root_is_refused_before_the_record_is_touched(self):
        code, res = self.run_it("id-1", "--root", "/")
        self.assertEqual((code, self.asked), (1, []))
        self.assertIn("only its own brain", res["refused"])

    def test_a_refusal_or_another_sessions_run_starts_no_script(self):
        for took, code in (({"ok": False, "refused": "expired"}, 1), (ValueError("no output"), 1),
                           ({"ok": True, "superseded_by": "id-2"}, 0), ({"ok": True, "record": {"event": "close"}}, 1)):
            self.asked, self.state["consume"] = [], took
            got, res = self.run_it()
            self.assertEqual((got, self.asked), (code, ["journal_state consume"]), took)
            self.assertFalse(res["completed"])

    def test_a_broken_script_is_named_and_the_others_still_report(self):
        self.out["memory_lint"] = ValueError("exit 3: boom")
        self.out["storage_scan"] = {"low_space": True, "free_gb": 4}
        code, res = self.run_it()
        self.assertEqual(code, 0)
        self.assertEqual(res["failed"], [{"source": "memory_lint", "error": "exit 3: boom"}])
        self.assertEqual(self.sources(res), ["storage_scan"])
        self.assertFalse(res["nothing_to_report"])

    def test_a_record_that_cannot_be_completed_is_a_failure(self):
        self.state["complete-open"] = {"ok": False, "refused": "gone"}
        code, res = self.run_it()
        self.assertEqual((code, res["completed"], res["not_completed"]), (1, False, "gone"))
        self.assertNotIn("refused", res)
        self.assertFalse(res["nothing_to_report"])

    def test_the_last_page_gives_its_open_items_only(self):
        self.page("2020-01-01", "- Carries: an older one\n")
        self.page("2020-01-02", "- Carries: finish the table\n- Carries: none\n\n## Next actions\n\n- None.\n\n"
                                "## Open questions\n\n" + "".join(f"- q{i}\n" for i in range(14)))
        _code, res = self.run_it()
        self.assertEqual(res["previous_journal"], "journal/2020/01/2020-01-02.md")
        got = res["findings"][0]["detail"]
        self.assertEqual(set(got), {"carries", "open_questions"})
        self.assertEqual(got["carries"], ["finish the table"])
        self.assertEqual((len(got["open_questions"]), got["open_questions"][-1]), (13, "... 2 more lines in the page"))

    def test_night_off_is_not_asked_and_an_unread_report_is_named_once(self):
        night = self.root / "night"
        night.mkdir()
        (night / "live-2020-01-02.md").write_text("x")
        (self.root / "memory").mkdir()
        with mock.patch.object(op, "runtime_dir", lambda *_a: night):
            _c, res = self.run_it()
            self.assertEqual(res["findings"][0]["detail"]["unread_report"], "night/live-2020-01-02.md")
            self.page("2020-01-02", "- Night report live-2020-01-02.md judged\n")
            (self.root / "memory/night-review.md").write_text("- [ ] one\n- [x] two\n")
            _c, res = self.run_it()
            self.assertEqual(res["findings"][-1]["detail"], {"mode": "live", "open_review_items": 1})
        self.cfg["night"]["mode"], self.asked = "off", []
        self.run_it()
        self.assertNotIn("night_consolidate", self.asked)

    def test_readers_keep_what_needs_the_model(self):
        stale = "a.md: stale (review_due_at 2020-01-01); verify before use"
        cases = (
            (op.upkeep, {"due": [{"id": "memory-review"}]}, (None, None)),
            (op.upkeep, {"mode": "autonomous", "due": [{"id": "inbox"}]}, "inbox"),
            (op.upkeep, {"due": [], "broken": ["x.py"]}, "x.py"),
            (op.storage, {"stale": ["/t/a"], "stale_mb": 7, "delete_command": "rm -rf /t/a"}, "rm -rf /t/a"),
            (op.trimmed, {"audit_files_removed": 2, "approval_lines_removed": 0}, (None, {"audit_files_removed": 2})),
            (op.compute, {"remeasured": True, "why": "first run", "profile": {"suite_jobs": 4}},
             (None, {"why": "first run", "suite_jobs": 4})),
            (op.compute, {"remeasured": True, "why": "machine changed", "profile": {"suite_jobs": 4}},
             ({"why": "machine changed", "suite_jobs": 4}, None)),
            (op.golden, {"due": True, "reason": "late"}, ("late", None)),
            (op.memory, {"errors": [], "warnings": [stale]}, (None, None)),
            (op.memory, {"errors": ["e"], "warnings": [stale, "w"]}, (["e", "w"], None)))
        for fn, data, want in cases:
            got = fn(data, self.cfg, "")
            if isinstance(want, str):
                self.assertIn(want, json.dumps(got[0]))
            else:
                self.assertEqual(got, want, (fn.__name__, data))

    def test_own_checks_and_prune_proposals(self):
        self.cfg["journal"] = {"opening_checks": "checks.md"}
        (self.root / ".brain").mkdir()
        (self.root / ".brain/prune-proposals.md").write_text("- [ ] drop x\n")
        self.assertEqual(self.sources(self.run_it()[1]), [])  # no such file, proposals not asked for
        (self.root / "checks.md").write_text("x")
        self.cfg["upkeep"] = {"delicate": "ask"}
        self.assertEqual(self.sources(self.run_it()[1]), ["prune_proposals", "own_checks"])

    def test_call_reads_the_real_script_or_says_why_not(self):
        d = self.root / ".claude/skills/s/scripts"
        d.mkdir(parents=True)
        for name, body in (("good", "print('{\"a\": 1}')"), ("text", "print('hi')"),
                           ("bad", "import sys; sys.exit('boom')"), ("slow", "import time; time.sleep(20)"),
                           ("no", "print('{\"ok\": false, \"error\": \"full\"}')"),
                           ("unread", "print('{\"error\": \"no file\"}'); raise SystemExit(1)"),
                           ("refused", "print('{\"ok\": false, \"refused\": \"late\"}')")):
            (d / f"{name}.py").write_text(body)

        def call(name, seconds=20):
            return op.call(f"s/scripts/{name}.py", [], time.monotonic() + seconds)
        with mock.patch.object(op, "ROOT", self.root):
            self.assertEqual(call("good"), {"a": 1})
            self.assertEqual(call("refused")["refused"], "late")
            for name, why in (("text", "hi"), ("bad", "boom"), ("no", "full"), ("unread", "no file"),
                              ("missing", "exit 2")):
                with self.assertRaisesRegex(ValueError, why):
                    call(name)
            for seconds in (0.2, -5):
                with self.assertRaisesRegex(ValueError, "no answer"):
                    call("slow", seconds)

    def test_all_the_time_limits_fit_in_one_bash_call(self):
        self.assertLess(2 * op.STATE_S + op.SCANS_S, 120)


class DescriptionCapTests(unittest.TestCase):
    SKILL, AGENT = ".claude/skills/a/SKILL.md", ".claude/agents/b.md"

    def findings(self, files, lock=()):
        with tempfile.TemporaryDirectory() as t:
            root = Path(t)
            for rel, text in files.items():
                (root / rel).parent.mkdir(parents=True, exist_ok=True)
                (root / rel).write_text(text, encoding="utf-8")
            if lock:
                (root / ".brain").mkdir()
                (root / ".brain/kernel-lock.json").write_text(json.dumps({"files": dict.fromkeys(lock, "0")}))
            return brain_lint.description_findings(root)

    def both(self, n, m):
        return {self.SKILL: f"---\nname: a\ndescription: {'x' * n}\nwhen_to_use: {'y' * 100}\n---\n",
                self.AGENT: f"---\ndescription: '{'x' * m}'\n---\n"}

    def test_caps_by_kind_and_severity_by_owner(self):
        self.assertEqual(self.findings(self.both(300, 250), (self.SKILL, self.AGENT)), ([], []))
        errors, warnings = self.findings(self.both(301, 251), (self.SKILL,))
        self.assertEqual((len(errors), len(warnings)), (1, 1))
        self.assertIn("is 401 characters, cap 400", errors[0])
        self.assertIn("is 251 characters, cap 250", warnings[0])

    def test_folded_text_is_joined_and_the_body_is_not_counted(self):
        folded = "---\ndescription: >-\n  " + "x" * 200 + "\n\n  " + "x" * 199 + "\nname: a\n---\ndescription: "
        self.assertEqual(self.findings({self.SKILL: folded + "z" * 900}), ([], []))
        self.assertEqual(self.findings({self.SKILL: "no front matter " + "z" * 900}), ([], []))


if __name__ == "__main__":
    unittest.main()
