"""Acceptance tests for Pangea 0.3.76, requirements R3 (`brain_push.py run --log`) and R4
(consolidation closes itself). Synthetic data only.

Run from the brain root:
    python3 -m unittest .brain/evals/hooks/test_lighter_sessions.py -v
"""
from __future__ import annotations

import contextlib
import io
import json
import os
import re
import shlex
import shutil
import subprocess
import sys
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent))

import test_brain_push  # noqa: E402
import test_hooks  # noqa: E402


class AcceptanceLogCommitTests(unittest.TestCase):
    """R3: one command for the journal line and the commit. One fixture repository, reset per test."""

    TODAY = "journal/2027/01/2027-01-15.md"
    YESTERDAY = "journal/2027/01/2027-01-14.md"
    # 00:30 in Rome is still the 14th in UTC: "today" is the brain's local date
    NOW = "2027-01-15T00:30:00+01:00"
    # CRLF on one line, a tab, trailing spaces, non-ASCII, no final newline: restore must keep every byte
    BODY = ("\n# 2027-01-15\n\n## Goal\n\nSynthetic goal, città.\r\n\n## Log\n\n- first synthetic entry\n"
            "- second synthetic entry\n\n## Carries\n\n- synthetic carry\t \n- last line  ")

    @classmethod
    def setUpClass(cls):
        env = mock.patch.dict(os.environ, {"BRAIN_TEST_NOW": cls.NOW})
        env.start()
        cls.addClassCleanup(env.stop)
        os.environ.pop("CLAUDE_CODE_REMOTE", None)
        cls.fx = test_brain_push.PushCase("setUp")
        cls.fx.setUp()
        cls.addClassCleanup(cls.fx.tearDown)
        cfg = cls.fx.root / ".brain/config.md"
        cfg.write_text(re.sub(r'"timezone": "[^"]*"', '"timezone": "Europe/Rome"',
                              cfg.read_text(encoding="utf-8")), encoding="utf-8")
        cls.put(cls.YESTERDAY, cls.page("open", "\n# 2027-01-14\n\n## Log\n\n- yesterday entry\n", "2027-01-14"))
        cls.put(cls.TODAY, cls.page("open", cls.BODY))
        test_brain_push.sh(cls.fx.root, "add", "-A")
        test_brain_push.sh(cls.fx.root, "commit", "-q", "-m", "fixture: journal pages")
        test_brain_push.sh(cls.fx.root, "push", "-q", "origin", "main")
        cls.base = cls.fx.head()
        code, res = cls.fx.push("check")  # a fixture that fails its own pre-checks would prove nothing
        if code != 0:
            raise AssertionError(f"fixture brain does not pass the pre-checks: {res}")

    def setUp(self):
        sh, root = test_brain_push.sh, self.fx.root
        sh(root, "reset", "-q", "--hard", self.base)
        sh(root, "clean", "-q", "-fd")
        sh(self.fx.remote, "update-ref", "refs/heads/main", self.base)

    @staticmethod
    def page(status, body, date="2027-01-15"):
        return (f"---\ndate: {date}\ntimezone: Europe/Rome\nstatus: {status}\n"
                f"opened_at: {date}T00:10:00+01:00\nclosed_at: "
                f"{date + 'T00:20:00+01:00' if status == 'closed' else 'null'}\n"
                f"schema_version: 1\n---\n{body}")

    @classmethod
    def put(cls, rel, text):
        p = cls.fx.root / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_bytes(text.encode("utf-8"))

    def raw(self, rel=None):
        p = self.fx.root / (rel or self.TODAY)
        return p.read_bytes() if p.exists() else None

    def git(self, *args):
        return test_brain_push.sh(self.fx.root, *args)

    def push(self, *args):
        """(exit code, JSON result); a usage error from argparse gives (code, {})."""
        try:
            with contextlib.redirect_stderr(io.StringIO()):
                return self.fx.push(*args)
        except SystemExit as stop:
            return stop.code, {}

    def lines(self, data):
        return [ln.rstrip() for ln in data.decode("utf-8").splitlines() if ln.strip()]

    def log_section(self, data):
        got, inside = [], False
        for ln in self.lines(data):
            if ln.startswith("## "):
                inside = ln == "## Log"
            elif inside:
                got.append(ln)
        return got

    def committed(self):
        return sorted(p for p in self.git("show", "--name-only", "--format=", "HEAD").split("\n") if p)

    def hook(self, repo, name):
        """A git hook that refuses and leaves a marker; returns (hook file, marker)."""
        d = self.fx.tmp / f"hooks-{self.id().rsplit('.', 1)[-1]}"
        d.mkdir(exist_ok=True)
        marker = d / "ran"
        bare = (repo / "HEAD").is_file()
        # git receive-pack skips a core.hooksPath with a non-ASCII sign in it (the fixture folder has one)
        script = (repo / "hooks" if bare else d) / name
        script.parent.mkdir(exist_ok=True)
        script.write_text(f"#!/bin/sh\necho ran > {shlex.quote(str(marker))}\nexit 1\n", encoding="utf-8")
        script.chmod(0o755)
        self.addCleanup(shutil.rmtree, d, True)
        if bare:
            self.addCleanup(script.unlink, True)
        else:
            test_brain_push.sh(repo, "config", "core.hooksPath", str(d))
            self.addCleanup(test_brain_push.sh, repo, "config", "--unset", "core.hooksPath")
        return script, marker

    def assert_nothing_done(self, args, page_before):
        head, rhead = self.fx.head(), self.fx.remote_head()
        code, res = self.push(*args)
        self.assertNotEqual(code, 0, res)
        self.assertEqual(self.raw(), page_before)
        self.assertEqual((self.fx.head(), self.fx.remote_head()), (head, rhead))
        self.assertEqual(self.git("diff", "--cached", "--name-only"), "")

    def assert_accepted(self):
        """The control of a refusal: with the cause removed, the same kind of run works."""
        code, res = self.push("run", "--log", "accepted entry", "-m", "control")
        self.assertEqual(code, 0, res)
        self.assertEqual(self.log_section(self.raw())[-1], "- accepted entry")

    def test_log_adds_the_last_entry_of_log_and_commits_the_page(self):
        before = self.lines(self.raw())
        line = r"built the thing \1 $HOME `x` città"
        code, res = self.push("run", "--log", line, "-m", "work")
        self.assertEqual(code, 0, res)
        at = before.index("- second synthetic entry") + 1
        self.assertEqual(self.lines(self.raw()), before[:at] + [f"- {line}"] + before[at:])
        self.assertEqual(self.committed(), [self.TODAY])
        self.assertEqual(self.git("status", "--porcelain"), "")
        self.assertEqual(self.fx.remote_head(), self.fx.head())

    def test_log_goes_into_an_empty_log_section_that_ends_the_page(self):
        self.put(self.TODAY, self.page("open", "\n# 2027-01-15\n\n## Goal\n\n## Log"))
        code, res = self.push("run", "--log", "only entry", "-m", "work")
        self.assertEqual(code, 0, res)
        self.assertEqual(self.log_section(self.raw()), ["- only entry"])
        self.assertIn("## Log", self.lines(self.raw()))

    def test_log_with_only_commits_those_paths_and_the_page(self):
        self.fx.w("notes/mine.md", "synthetic mine\n")
        self.fx.w("notes/theirs.md", "synthetic other session\n")
        code, res = self.push("run", "--only", "notes/mine.md", "--log", "mine", "-m", "mine")
        self.assertEqual(code, 0, res)
        self.assertEqual(self.committed(), [self.TODAY, "notes/mine.md"])
        self.assertEqual(self.git("status", "--porcelain", "--untracked-files=all"), "?? notes/theirs.md\n")
        self.assertEqual(self.fx.remote_head(), self.fx.head())

    def test_log_without_only_commits_every_change(self):
        self.fx.w("notes/a.md", "synthetic a\n")
        self.fx.w("notes/b.md", "synthetic b\n")
        code, res = self.push("run", "--log", "all of it", "-m", "all")
        self.assertEqual(code, 0, res)
        self.assertEqual(self.committed(), [self.TODAY, "notes/a.md", "notes/b.md"])
        self.assertEqual(self.git("status", "--porcelain"), "")

    def test_repeated_log_adds_one_entry_each_in_the_order_given(self):
        old = self.log_section(self.raw())
        code, res = self.push("run", "--log", "zeta", "--log", "alpha", "--log", "mid", "-m", "three")
        self.assertEqual(code, 0, res)
        self.assertEqual(self.log_section(self.raw()), old + ["- zeta", "- alpha", "- mid"])
        self.assertEqual(self.committed(), [self.TODAY])

    def test_log_is_refused_without_a_page_for_today(self):
        (self.fx.root / self.TODAY).unlink()
        yesterday = self.raw(self.YESTERDAY)
        self.assert_nothing_done(("run", "--log", "entry", "-m", "no page"), None)
        self.assertEqual(self.raw(self.YESTERDAY), yesterday)
        self.put(self.TODAY, self.page("open", self.BODY))
        self.assert_accepted()

    def test_log_is_refused_on_a_page_that_is_not_open(self):
        for status in ("closed", "close-pending"):
            with self.subTest(status=status):
                self.put(self.TODAY, self.page(status, self.BODY))
                self.assert_nothing_done(("run", "--log", "entry", "-m", "shut"), self.raw())
        self.put(self.TODAY, self.page("open", self.BODY))
        self.assert_accepted()

    def test_log_is_refused_without_a_log_heading(self):
        self.put(self.TODAY, self.page("open", "\n# 2027-01-15\n\n## Goal\n\nLog\n\n## Logbook\n\n- not the log\n"))
        self.assert_nothing_done(("run", "--log", "entry", "-m", "no heading"), self.raw())
        self.put(self.TODAY, self.page("open", self.BODY))
        self.assert_accepted()

    def test_log_is_refused_for_an_empty_line(self):
        before = self.raw()
        self.assert_nothing_done(("run", "--log", "", "-m", "empty"), before)
        self.assert_nothing_done(("run", "--log", "good entry", "--log", "", "-m", "empty second"), before)
        self.assert_accepted()

    def test_log_is_refused_for_a_line_break_in_the_text(self):
        before = self.raw()
        for text in ("two\nlines", "two\rlines", "two\r\nlines", "trailing\n", "\nleading"):
            with self.subTest(text=text):
                self.assert_nothing_done(("run", "--log", "good entry", "--log", text, "-m", "break"), before)
        self.assert_accepted()

    def test_check_does_not_take_log(self):
        before, head = self.raw(), self.fx.head()
        code, res = self.push("check", "--log", "entry")
        self.assertNotEqual(code, 0, res)
        self.assertEqual((self.raw(), self.fx.head()), (before, head))
        self.assert_accepted()

    def test_a_failed_pre_check_leaves_the_page_byte_for_byte(self):
        self.put(self.TODAY, self.page("open", self.BODY + "\nuncommitted hand-written line "))
        before = self.raw()
        self.fx.w("notes/leak.md", "token: sk-ant-" + "A" * 40 + "\n")
        self.assert_nothing_done(("run", "--log", "entry", "-m", "secret file"), before)
        (self.fx.root / "notes/leak.md").unlink()
        self.assert_nothing_done(("run", "--expect-head", "0" * 12, "--log", "entry", "-m", "moved"), before)
        self.assert_accepted()

    def test_a_secret_in_the_log_line_is_never_committed(self):
        before = self.raw()
        self.assert_nothing_done(("run", "--log", "token: sk-ant-" + "A" * 40, "-m", "secret line"), before)
        self.assert_accepted()

    def test_a_refused_commit_leaves_the_page_byte_for_byte(self):
        self.put(self.TODAY, self.page("open", self.BODY + "\nuncommitted hand-written line "))
        before = self.raw()
        script, marker = self.hook(self.fx.root, "pre-commit")
        head, rhead = self.fx.head(), self.fx.remote_head()
        code, res = self.push("run", "--log", "one", "--log", "two", "-m", "refused")
        self.assertNotEqual(code, 0, res)
        self.assertTrue(marker.exists(), f"the commit was never attempted: {res}")
        self.assertEqual(self.raw(), before)
        self.assertEqual((self.fx.head(), self.fx.remote_head()), (head, rhead))
        script.unlink()
        self.assert_accepted()

    def test_a_missing_message_leaves_the_page_byte_for_byte(self):
        before = self.raw()
        head = self.fx.head()
        code, res = self.push("run", "--log", "entry")
        self.assertNotEqual(code, 0, res)
        self.assertEqual((self.raw(), self.fx.head()), (before, head))
        self.assert_accepted()

    def test_the_entry_stays_when_only_the_push_fails(self):
        _, marker = self.hook(self.fx.remote, "pre-receive")
        head = self.fx.head()
        code, res = self.push("run", "--log", "kept entry", "-m", "push fails")
        self.assertEqual(code, 1, res)
        self.assertTrue(marker.exists(), res)
        self.assertNotEqual(self.fx.head(), head)
        self.assertEqual(self.fx.remote_head(), head)
        self.assertEqual(self.log_section(self.raw())[-1], "- kept entry")
        self.assertIn("- kept entry", self.git("show", f"HEAD:{self.TODAY}"))
        self.assertEqual(self.git("status", "--porcelain"), "")

    def test_the_same_log_after_a_failed_push_is_not_added_twice(self):
        script, _ = self.hook(self.fx.remote, "pre-receive")
        args = ("run", "--log", "once only", "-m", "retried")
        code, res = self.push(*args)
        self.assertEqual(code, 1, res)
        head, page = self.fx.head(), self.raw()
        script.unlink()
        code, res = self.push(*args)
        self.assertEqual(code, 0, res)
        self.assertEqual(self.raw(), page)
        self.assertEqual(self.log_section(self.raw()).count("- once only"), 1)
        self.assertEqual(self.fx.head(), head)
        self.assertEqual(self.fx.remote_head(), head)

    # Another session writes the page while the pre-checks run (code review, 2026-12-23).

    def meanwhile(self, change):
        """Run `change(page text) -> new text` on today's page inside the pre-checks."""
        real = test_brain_push.brain_push.precheck

        def during(*args, **kw):
            page = self.fx.root / self.TODAY
            page.write_bytes(change(page.read_bytes().decode("utf-8")).encode("utf-8"))
            return real(*args, **kw)
        return mock.patch.object(test_brain_push.brain_push, "precheck", during)

    def test_a_refusal_keeps_what_another_session_wrote_below(self):
        def peer(text):
            return text.replace("- tests pass\n", "- tests pass\n- parser rewritten - tests pass\n")
        with self.meanwhile(peer):
            code, res = self.push("run", "--expect-head", "0" * 12, "--log", "tests pass", "-m", "x")
        self.assertEqual(code, 1, res)
        self.assertEqual(self.log_section(self.raw()),
                         ["- first synthetic entry", "- second synthetic entry", "- parser rewritten - tests pass"])

    def test_a_refusal_never_removes_an_older_equal_entry(self):
        with self.meanwhile(lambda text: self.page("open", self.BODY.replace("Synthetic goal", "New goal"))):
            code, res = self.push("run", "--expect-head", "0" * 12, "--log", "first synthetic entry", "-m", "x")
        self.assertEqual(code, 1, res)
        self.assertIn("changed meanwhile", " ".join(res["problems"]))
        self.assertEqual(self.raw(), self.page("open", self.BODY.replace("Synthetic goal", "New goal")).encode("utf-8"))

    def test_a_line_lost_before_the_commit_is_not_answered_ok(self):
        self.fx.w("notes/mine.md", "synthetic mine\n")
        with self.meanwhile(lambda text: self.page("open", self.BODY)):
            code, res = self.push("run", "--only", "notes/mine.md", "--log", "lost line", "-m", "x")
        self.assertEqual((code, res["ok"]), (1, False), res)
        self.assertIn("not in the committed", " ".join(res["problems"]))

    def test_a_line_equal_to_an_earlier_entry_that_is_not_last_is_added(self):
        old = self.log_section(self.raw())
        code, res = self.push("run", "--log", "first synthetic entry", "-m", "again")
        self.assertEqual(code, 0, res)
        self.assertEqual(self.log_section(self.raw()), old + ["- first synthetic entry"])

    def test_without_log_behaviour_and_output_are_unchanged(self):
        self.put(self.TODAY, self.page("open", self.BODY + "\nuncommitted line"))
        before = self.raw()
        self.fx.w("notes/mine.md", "synthetic mine\n")
        code, res = self.push("run", "--only", "notes/mine.md", "-m", "no log")
        self.assertEqual(code, 0, res)
        self.assertEqual(sorted(res), sorted(["ok", "mode", "git_mode", "checks", "commit", "pushed",
                                              "waited_s", "committed_paths", "remote_head"]))
        self.assertEqual(self.committed(), ["notes/mine.md"])
        self.assertEqual(self.raw(), before)
        (self.fx.root / self.TODAY).unlink()  # no page for today matters only to --log
        self.fx.w("notes/other.md", "synthetic other\n")
        code, res = self.push("run", "--only", "notes/other.md", "-m", "no page")
        self.assertEqual(code, 0, res)


class AcceptanceClaimClosesTests(unittest.TestCase):
    """R4: a claim is marked done when the claiming session ends a turn."""

    CLI = test_hooks.SRC / ".claude/skills/brain-memory/scripts/observations.py"

    @classmethod
    def setUpClass(cls):
        env = mock.patch.dict(os.environ)
        env.start()
        cls.addClassCleanup(env.stop)
        os.environ.pop("CLAUDE_CODE_REMOTE", None)
        cls.b = test_hooks.Brain()
        cls.addClassCleanup(cls.b.cleanup)

    def setUp(self):
        shutil.rmtree(self.b.root / ".brain/runtime.nosync", ignore_errors=True)

    def obs(self, *sub):
        return self.b.root.joinpath(".brain", "runtime.nosync", "observations", *sub)

    def event(self, name, session, **extra):
        rc, out, err = self.b.hook("capture.py", {"session_id": session, "hook_event_name": name,
                                                  "cwd": str(self.b.root), **extra})
        self.assertEqual(rc, 0, err)
        return out

    def prompt(self, session, text="synthetic ask"):
        out = self.event("UserPromptSubmit", session, prompt=text)
        return test_hooks.ctx(out)

    def stop(self, session, message="synthetic answer"):
        return self.event("Stop", session, last_assistant_message=message)

    def end(self, session):
        self.event("SessionEnd", session, reason="exit")

    def ended(self, session, text="synthetic earlier ask"):
        self.prompt(session, text)
        self.end(session)

    def claim(self, claimer="sess-B", *earlier):
        """End the earlier sessions, then let `claimer` claim them at its first prompt."""
        for s in earlier or ("sess-A",):
            self.ended(s)
        block = self.prompt(claimer, "opening ask")
        for s in earlier or ("sess-A",):
            self.assertTrue(self.obs("claimed", claimer, f"{s}.jsonl").exists(), block)
        return block

    def assert_done(self, claimer="sess-B", *sessions):
        for s in sessions or ("sess-A",):
            self.assertTrue(self.obs("done", f"{s}.jsonl").exists(), s)
            self.assertFalse(self.obs("pending", f"{s}.jsonl").exists(), s)
            self.assertFalse(self.obs("claimed", claimer, f"{s}.jsonl").exists(), s)

    def cli_done(self, session):
        p = subprocess.run([test_hooks.PY, str(self.CLI), "done", "--session", session, "--root",
                            str(self.b.root)], capture_output=True, text=True, env=self.b.env(), timeout=30)
        self.assertEqual(p.returncode, 0, p.stderr)
        return json.loads(p.stdout)["done"]

    def test_the_stop_of_the_claiming_session_marks_its_claim_done(self):
        self.claim("sess-B", "sess-A", "sess-C")
        self.assertIsNone(self.stop("sess-B"))
        self.assert_done("sess-B", "sess-A", "sess-C")

    def test_a_stop_without_a_last_message_also_closes_the_claim(self):
        self.claim()
        self.event("Stop", "sess-B")
        self.assert_done()

    def test_the_stop_of_another_session_leaves_the_claim(self):
        self.claim()
        self.prompt("sess-C")
        self.stop("sess-C")
        self.assertTrue(self.obs("claimed", "sess-B", "sess-A.jsonl").exists())
        self.stop("sess-B")
        self.assert_done()

    def test_a_claim_closed_by_stop_is_not_given_back_at_session_end(self):
        self.claim()
        self.stop("sess-B")
        self.end("sess-B")
        self.assert_done()
        self.assertNotIn("synthetic earlier ask", self.prompt("sess-C"))

    def test_a_session_that_ends_without_any_stop_gives_the_claim_back(self):
        self.claim()
        self.end("sess-B")
        self.assertTrue(self.obs("pending", "sess-A.jsonl").exists())
        self.assertFalse(self.obs("done", "sess-A.jsonl").exists())
        self.assertFalse(self.obs("claimed", "sess-B", "sess-A.jsonl").exists())
        self.assertIn("synthetic earlier ask", self.prompt("sess-C"))

    def test_a_claim_whose_digest_never_arrived_goes_back(self):
        self.claim()  # as when the hook dies between the claim and its answer
        record = self.obs("pending", "sess-B.jsonl")
        record.write_text("".join(ln for ln in record.read_text(encoding="utf-8").splitlines(True)
                                  if '"digest"' not in ln), encoding="utf-8")
        self.stop("sess-B")
        self.assertTrue(self.obs("claimed", "sess-B", "sess-A.jsonl").exists())
        self.end("sess-B")
        self.assertTrue(self.obs("pending", "sess-A.jsonl").exists())

    def test_an_older_digest_given_back_does_not_close_a_claim_never_delivered(self):
        self.claim()
        self.stop("sess-B")
        self.end("sess-B")
        self.prompt("sess-C", "third ask")  # claims sess-B, whose record holds a digest
        self.assertTrue(self.obs("claimed", "sess-C", "sess-B.jsonl").exists())
        self.prompt("sess-B", "resumed ask")  # a resume starts a new record
        self.end("sess-C")                    # gives the old record back into it
        self.assertIn("resumed ask", self.obs("pending", "sess-B.jsonl").read_text(encoding="utf-8"))
        self.assertIn("opening ask", self.obs("pending", "sess-B.jsonl").read_text(encoding="utf-8"))
        undelivered = self.obs("claimed", "sess-B", "sess-D.jsonl")  # the hook died after this claim
        undelivered.parent.mkdir(parents=True, exist_ok=True)
        undelivered.write_text('{"kind": "prompt", "text": "synthetic lost ask"}\n', encoding="utf-8")
        self.stop("sess-B")
        self.assertTrue(undelivered.exists())
        self.assertFalse(self.obs("done", "sess-D.jsonl").exists())

    def test_done_after_the_claim_closed_itself_answers_zero(self):
        self.claim()
        self.stop("sess-B")
        self.assertEqual(self.cli_done("sess-B"), 0)
        self.assert_done()

    def test_done_before_any_stop_still_marks_the_claim(self):
        self.claim()
        self.assertEqual(self.cli_done("sess-B"), 1)
        self.stop("sess-B")
        self.assert_done()

    def test_the_offer_no_longer_asks_to_run_the_command(self):
        block = self.claim()
        self.assertIn("<brain-observations", block)
        self.assertIn("synthetic earlier ask", block)
        self.assertNotIn("observations.py", block)

    def test_the_offer_says_the_digest_is_enough_and_the_skill_only_to_save(self):
        header = self.claim().split("<brain-observations")[0].lower()
        self.assertIn("enough", header)
        self.assertIn("skill", header)
        self.assertRegex(header, r"\b(only|unless)\b[^.]*\bsav|\bsav[^.]*\bonly\b")

    def test_a_cloud_session_still_does_nothing_at_stop(self):
        self.claim()
        record = self.obs("pending", "sess-B.jsonl")
        before = record.read_bytes()
        with mock.patch.dict(os.environ, {"CLAUDE_CODE_REMOTE": "true"}):
            self.assertIsNone(self.stop("sess-B"))
        self.assertTrue(self.obs("claimed", "sess-B", "sess-A.jsonl").exists())
        self.assertFalse(self.obs("done", "sess-A.jsonl").exists())
        self.assertEqual(record.read_bytes(), before)
        self.stop("sess-B")  # the same event on the Mac closes it
        self.assert_done()


class AcceptanceLogReportTests(AcceptanceLogCommitTests):
    """R3: what a refused or half-done run answers (mutation pass, 2026-12-23).

    Inherited tests are switched off below: they run once, in their own class.
    """

    def after_checks(self, do):
        """Run `do()` right after the real pre-checks."""
        real = test_brain_push.brain_push.precheck

        def late(*args, **kw):
            got = real(*args, **kw)
            do()
            return got
        return mock.patch.object(test_brain_push.brain_push, "precheck", late)

    def test_a_line_lost_is_reported_also_when_the_push_fails(self):
        self.fx.w("notes/mine.md", "synthetic mine\n")
        self.hook(self.fx.remote, "pre-receive")
        with self.meanwhile(lambda text: self.page("open", self.BODY)):
            code, res = self.push("run", "--only", "notes/mine.md", "--log", "lost line", "-m", "x")
        self.assertEqual(code, 1, res)
        self.assertIn("not in the committed", " ".join(res["problems"]))

    def test_a_clean_refusal_reports_no_log_problem(self):
        code, res = self.push("run", "--expect-head", "0" * 12, "--log", "entry", "-m", "moved")
        self.assertEqual(code, 1, res)
        self.assertEqual([p for p in res["problems"] if p.startswith("log:")], [])

    def test_a_cloud_refusal_on_main_leaves_the_page(self):
        before, head = self.raw(), self.fx.head()
        with mock.patch.dict(os.environ, {"CLAUDE_CODE_REMOTE": "true"}):
            code, res = self.push("run", "--log", "entry", "-m", "cloud")
        self.assertEqual(code, 1, res)
        self.assertIn("refused", res)
        self.assertEqual((self.raw(), self.fx.head()), (before, head))

    def test_log_in_local_mode_commits_the_page_and_keeps_it(self):
        cfg = self.fx.root / ".brain/config.md"
        test_brain_push.set_git(cfg, "push_on_close", "false")
        test_brain_push.set_git(cfg, "commit_on_close", "true")
        self.git("commit", "-q", "-am", "local mode")
        code, res = self.push("run", "--log", "local entry", "-m", "local")
        self.assertEqual((code, res["git_mode"]), (0, "local"), res)
        self.assertEqual(self.log_section(self.raw())[-1], "- local entry")
        self.assertIn("- local entry", self.git("show", f"HEAD:{self.TODAY}"))

    def test_a_change_after_the_checks_is_refused_and_the_page_restored(self):
        before, head = self.raw(), self.fx.head()
        with self.after_checks(lambda: self.fx.w("notes/late.md", "synthetic late\n")):
            code, res = self.push("run", "--log", "entry", "-m", "race")
        self.assertEqual(code, 1, res)
        self.assertIn("differs", " ".join(res["problems"]))
        self.assertEqual((self.raw(), self.fx.head()), (before, head))
        self.assertEqual(self.git("diff", "--cached", "--name-only"), "")

    def test_a_path_that_covers_the_page_is_not_named_twice(self):
        code, res = self.push("run", "--log", "entry", "-m", "first")
        self.assertEqual(code, 0, res)
        code, res = self.push("run", "--only", "journal", "--log", "entry", "-m", "again")
        self.assertEqual(code, 0, res)
        self.assertNotIn(self.TODAY, res["note"])

    def test_a_page_that_cannot_be_restored_is_reported(self):
        page = self.fx.root / self.TODAY
        with self.after_checks(lambda: page.write_bytes(b"\xff\xfe synthetic")):
            code, res = self.push("run", "--expect-head", "0" * 12, "--log", "entry", "-m", "x")
        self.assertEqual(code, 1, res)
        self.assertIn("not put back", " ".join(res.get("problems", [])))

    def test_a_refused_commit_with_log_is_not_answered_ok(self):
        self.hook(self.fx.root, "pre-commit")
        code, res = self.push("run", "--log", "entry", "-m", "refused")
        self.assertEqual((code, res["ok"]), (1, False), res)

    def test_a_missing_message_is_a_usage_error_and_not_ok(self):
        code, res = self.push("run", "--log", "entry")
        self.assertEqual((code, res["ok"]), (2, False), res)

    def test_a_refusal_names_the_status_of_the_page(self):
        self.put(self.TODAY, self.page("closed", self.BODY))
        code, res = self.push("run", "--log", "entry", "-m", "shut")
        self.assertEqual(code, 1, res)
        self.assertIn("is closed, not open", res["error"])

    def test_a_page_git_ignores_is_reported_as_not_committed(self):
        self.git("rm", "-q", "--cached", self.TODAY)
        self.git("commit", "-q", "-m", "today's page is ignored")
        exclude = self.fx.root / ".git/info/exclude"
        old = exclude.read_bytes() if exclude.exists() else b""
        self.addCleanup(exclude.write_bytes, old)
        exclude.parent.mkdir(exist_ok=True)
        exclude.write_bytes(old + f"\n{self.TODAY}\n".encode())
        self.fx.w("notes/mine.md", "synthetic mine\n")
        code, res = self.push("run", "--log", "entry", "-m", "ignored page")
        self.assertEqual(code, 1, res)
        self.assertIn("not in the committed", " ".join(res.get("problems", [])), res)

    def test_a_refusal_still_answers_with_its_checks_when_git_reset_fails(self):
        lock = self.fx.root / ".git/index.lock"
        self.addCleanup(lock.unlink, True)
        with self.after_checks(lambda: lock.write_bytes(b"")):
            code, res = self.push("run", "--expect-head", "0" * 12, "--log", "entry", "-m", "moved")
        self.assertEqual(code, 1, res)
        self.assertIn("checks", res)

    def test_a_remote_that_does_not_move_exits_one(self):
        with mock.patch.object(test_brain_push.brain_push, "remote_head", lambda *a: "0" * 40):
            code, res = self.push("run", "--log", "entry", "-m", "stale remote")
        self.assertEqual((code, res["ok"]), (1, False), res)


for _name in [n for n in dir(AcceptanceLogCommitTests) if n.startswith("test_")]:
    if _name not in vars(AcceptanceLogReportTests):
        setattr(AcceptanceLogReportTests, _name, None)


if __name__ == "__main__":
    unittest.main()
