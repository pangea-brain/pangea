"""Scripts that share a file name with a sandbox.excludedCommands entry (Pangea 0.3.72 R7, 2026-12-14).

Two skills may each ship a research_fetch.py (here outreach and deep-study); only the deep-study one is
excluded from the Bash sandbox. The guard refused the outreach one in every form, even bare from the
brain root, because it matched the excluded script by file name alone (reported by another brain).
A different file of the same name, at a relative path to an existing file under .claude/skills/,
matches no entry, so the sandbox holds it: the guard lets it run. Absolute, missing or
outside-skills paths keep the refusal; a glob entry fails closed. The excluded script keeps every
rule (bare form, brain root), also when written as another path to the same file. When two
same-named paths are both excluded, each runs in its own bare form.

Run from the brain root:
    python3 -m unittest discover -s .brain/evals/hooks -p test_excluded_same_name.py -v
"""
from __future__ import annotations

import json
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

import test_excluded_gate as base  # noqa: E402

DEEP = ".claude/skills/deep-study/scripts/research_fetch.py"
OUTREACH = ".claude/skills/outreach/scripts/research_fetch.py"


def add_outreach_file(root):
    p = root / OUTREACH
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text("# outreach research_fetch stand-in\n", encoding="utf-8")


class SameNameNotExcluded(base.Base):
    """Settings exclude only the deep-study research_fetch.py (base fixture)."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        add_outreach_file(cls.f.root)

    def test_missing_same_name_file_still_refused(self):
        # Only a real file under .claude/skills/ is let through (round-6 S5 keeps the rest refused).
        self.denied("python3 .claude/skills/nowhere/scripts/research_fetch.py status")

    def test_absolute_same_name_path_still_refused(self):
        self.denied(f"python3 '{self.f.root}/{OUTREACH}' status")
        self.denied("python3 /abs/path/.claude/skills/outreach/scripts/research_fetch.py status")

    def test_same_name_outside_skills_still_refused(self):
        # A brain's own script outside .claude/ is let through by the 0.3.70 rule
        # (test_guard_own_scripts_0370); elsewhere under .claude/ and outside the brain stay refused.
        for rel in (".claude/hooks/x/research_fetch.py", "../outside/research_fetch.py"):
            p = self.f.root / rel
            p.parent.mkdir(parents=True, exist_ok=True)
            p.write_text("# copy\n", encoding="utf-8")
            with self.subTest(rel=rel):
                self.denied(f"python3 {rel} status")

    def test_other_same_name_script_not_alone_still_refused(self):
        # Only the plain single command is let through: pipes, chains and a moving folder keep the refusal.
        for cmd in (f"python3 {OUTREACH} status | head", f"python3 {OUTREACH} status; ls",
                    f"cd projects/x && python3 ../../{OUTREACH} status"):
            with self.subTest(cmd=cmd):
                self.denied(cmd)

    def test_other_same_name_script_runs_sandboxed(self):
        for cmd in (f"python3 {OUTREACH} search --company acme --query 'team'",
                    f"python3 {OUTREACH} status",
                    f"python3 -B {OUTREACH} status"):
            with self.subTest(cmd=cmd):
                self.not_denied(cmd)

    def test_other_same_name_script_from_subfolder_runs_sandboxed(self):
        self.not_denied(f"python3 ../../{OUTREACH} status", str(self.f.root / "projects/x"))

    def test_excluded_script_keeps_bare_rules(self):
        for cmd in (f"python3 -B {DEEP} search q --provider exa",
                    f"python3 {DEEP} -B scrape https://example.org",
                    f"python3 ./{DEEP} search q --provider exa",
                    f"python3 '{self.f.root}/{DEEP}' search q --provider exa",
                    f"FOO=1 python3 {DEEP} search q --provider exa",
                    f"python3 {DEEP} search q --provider exa | cat"):
            with self.subTest(cmd=cmd):
                self.denied(cmd)

    def test_excluded_text_from_subfolder_refused(self):
        # excludedCommands matches the text: from another folder it would run a copy unsandboxed.
        self.assertIn("brain root", self.denied(f"python3 {DEEP} search q --provider exa",
                                                str(self.f.root / "projects/x")))

    def test_relative_path_to_excluded_file_refused(self):
        self.denied(f"python3 ../../{DEEP} search q --provider exa", str(self.f.root / "projects/x"))


class BothExcludedFixture(base.Fixture):
    def __init__(self):
        super().__init__()
        excluded = base.EXCLUDED + [f"python3 {OUTREACH} *"]
        (self.root / ".claude/settings.json").write_text(
            json.dumps({"sandbox": {"excludedCommands": excluded}}), encoding="utf-8")


class SameNameBothExcluded(base.Base):
    @classmethod
    def setUpClass(cls):
        cls.f = BothExcludedFixture()
        cls.g = base.load_guard()

    def test_both_excluded_paths_run_bare(self):
        for rel in (DEEP, OUTREACH):
            with self.subTest(rel=rel):
                self.not_denied(f"python3 {rel} status")

    def test_each_keeps_bare_rules(self):
        for rel in (DEEP, OUTREACH):
            for cmd in (f"python3 -B {rel} status", f"python3 {rel} status | cat", f"FOO=1 python3 {rel} status"):
                with self.subTest(cmd=cmd):
                    self.denied(cmd)
            with self.subTest(rel=rel, cwd="projects/x"):
                self.denied(f"python3 {rel} status", str(self.f.root / "projects/x"))


class GlobEntryFixture(base.Fixture):
    def __init__(self):
        super().__init__()
        excluded = base.EXCLUDED + ["python3 */research_fetch.py *"]
        (self.root / ".claude/settings.json").write_text(
            json.dumps({"sandbox": {"excludedCommands": excluded}}), encoding="utf-8")


class SameNameGlobEntry(base.Base):
    """An entry with a glob in its script path may match any same-named script: fail closed."""

    @classmethod
    def setUpClass(cls):
        cls.f = GlobEntryFixture()
        cls.g = base.load_guard()

    def test_same_name_script_refused_under_a_glob_entry(self):
        for cmd in ("python3 projects/x/research_fetch.py status", f"python3 -B {OUTREACH} status"):
            with self.subTest(cmd=cmd):
                self.denied(cmd)



class NameGlobEntryFixture(base.Fixture):
    def __init__(self):
        super().__init__()
        excluded = base.EXCLUDED + ["python3 .claude/skills/outreach/scripts/*.py *"]
        (self.root / ".claude/settings.json").write_text(
            json.dumps({"sandbox": {"excludedCommands": excluded}}), encoding="utf-8")
        add_outreach_file(self.root)


class SameNameNameGlobEntry(base.Base):
    """A glob in an entry's file name (filed under no script name) may match the same-named
    script too: fail closed (round-4 review finding 5)."""

    @classmethod
    def setUpClass(cls):
        cls.f = NameGlobEntryFixture()
        cls.g = base.load_guard()

    def test_same_name_script_refused_under_a_file_name_glob(self):
        self.denied(f"python3 {OUTREACH} status")

if __name__ == "__main__":
    unittest.main()
