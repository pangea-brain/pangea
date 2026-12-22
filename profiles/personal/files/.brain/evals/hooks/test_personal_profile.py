"""Structure tests for the personal profile.

Run from the brain root:
    python3 -m unittest discover -s .brain/evals/hooks -v

Checks what the profile promises: brain kind, direct memory writes and nudge
settings, the profile rules in AGENTS.md and CLAUDE.md, the three profile
skills with a Contract and a golden file, and the guide. No network.
"""
from __future__ import annotations

import json
import re
import unittest
from pathlib import Path

SRC = Path(__file__).resolve().parents[3]


def brain_config() -> dict:
    text = (SRC / ".brain/config.md").read_text(encoding="utf-8")
    return json.loads(re.search(r"```json brain-config\n(.*?)\n```", text, re.S).group(1))


class PersonalProfileTest(unittest.TestCase):
    def test_config(self):
        cfg = brain_config()
        self.assertEqual(cfg.get("profile"), "personal")
        self.assertEqual(cfg.get("brain_kind"), "personal")
        self.assertGreater(cfg["nudge"]["memory_every_turns"], 0)
        self.assertEqual(cfg["upkeep"]["mode"], "autonomous", "the owner never runs upkeep (migration 0036)")
        self.assertTrue((SRC / ".claude/skills/daily-journal/scripts/upkeep_scan.py").is_file())

    def test_profile_rules_present(self):
        agents = (SRC / "AGENTS.md").read_text(encoding="utf-8")
        self.assertIn("§ 14. Personal profile", agents)
        self.assertIn(".brain/profile.md", agents)
        self.assertTrue((SRC / ".brain/profile.md").is_file())
        claude = (SRC / "CLAUDE.md").read_text(encoding="utf-8")
        self.assertIn("## Personal profile", claude)
        self.assertNotIn("{{", claude)

    def test_skills_have_contract_and_golden(self):
        goldens = {"define-scope": "define-scope-personal.md", "tasks": "tasks.md", "career": "career.md"}
        for skill, golden in goldens.items():
            text = (SRC / ".claude/skills" / skill / "SKILL.md").read_text(encoding="utf-8")
            self.assertIn("## Contract", text, skill)
            self.assertTrue((SRC / ".brain/evals/golden" / golden).is_file(), golden)

    def test_personal_define_scope_started_from_the_file(self):
        text = (SRC / ".claude/skills/define-scope/SKILL.md").read_text(encoding="utf-8")
        self.assertIn("disable-model-invocation: true", text)  # brain_lint rule
        self.assertIn("(personal)", text)
        self.assertIn("reads `.claude/skills/define-scope/SKILL.md`",
                      (SRC / "CLAUDE.md").read_text(encoding="utf-8"))

    def test_guide(self):
        """One guide, in the owner's language or in English, and CLAUDE.md names the one that is there (0.3.74, L8)."""
        there = [n for n in ("GUIDA.md", "GUIDE.md") if (SRC / n).is_file()]
        self.assertEqual(len(there), 1, there)
        text = (SRC / there[0]).read_text(encoding="utf-8")
        self.assertIn({"GUIDA.md": "approvo", "GUIDE.md": "approved"}[there[0]], text)
        self.assertNotIn("{{", text)
        self.assertIn(f"`{there[0]}`", (SRC / "CLAUDE.md").read_text(encoding="utf-8"))


if __name__ == "__main__":
    unittest.main()
