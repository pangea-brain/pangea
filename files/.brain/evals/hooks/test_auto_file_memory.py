"""Mutation-tester pass (2026-12-22): file_memory, _retire, _unlist, _apply_caps, drop_index_line."""
from __future__ import annotations

import re
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from test_save_at_once_round2 import SaveAtOnceRound2Tests as R2  # noqa: E402


class MemExtraTests(R2):
    def raw_mem(self, id_, text, session="sess-A"):
        return self.wrote(self.put(f"memory/insights/{id_}.md", text), session)

    def set_caps(self, n="18"):
        """The fixture copies the hosting brain's config: put these caps in place of its own."""
        cfg = self.root / ".brain/config.md"
        text = re.sub(r'"section_caps":\s*\{[^}]*\},?\s*', "", cfg.read_text(encoding="utf-8"))
        text = re.sub(r",(\s*\})", r"\1", text)  # the host's caps may have been the last key
        text = text.replace('"memory_context": {', '"memory_context": {\n    "section_caps": {"Preferences": %s},' % n, 1)
        cfg.write_text(text, encoding="utf-8")
        self.assertEqual(text.count('"section_caps":'), 1)

    # ---- drop_index_line ----
    def test_drop_index_line_wrapped_rest_and_neighbours(self):
        import auto_file
        idx = ("# Idx\n\n- [a](insights/a.md) — x\n  wrapped a\n\t tab wrapped\n- [b](insights/b.md) — y\n"
               "  wrapped b\n\nnote: ](insights/a.md) in prose\n- [a2](insights/a2.md) — z\n")
        out = auto_file.drop_index_line(idx, "a")
        self.assertEqual(out, "# Idx\n\n- [b](insights/b.md) — y\n  wrapped b\n\n"
                              "note: ](insights/a.md) in prose\n- [a2](insights/a2.md) — z\n")
        self.assertEqual(auto_file.drop_index_line(idx, "nope"), idx)
        # a dropped entry directly followed by a blank and an indented line: the indent after a blank stays
        self.assertEqual(auto_file.drop_index_line("- [a](insights/a.md) — x\n\n  keep\n", "a"), "\n  keep\n")
        # the last entry
        self.assertEqual(auto_file.drop_index_line("# I\n- [a](insights/a.md) — x\n", "a"), "# I\n")

    # ---- _retire ----
    def test_retire_string_supersedes_log_and_notes(self):
        self.mem("m-old")
        out = self.mem("m-new", ("type: preference", "trust: user-said", "scope: general", "supersedes: m-old"))
        old = self.fm("memory/insights/m-old.md")
        self.assertEqual(old["status"], "superseded")
        self.assertEqual(old["superseded_by"], "m-new")
        self.assertIn("m-old retired", self.ctx(out))
        log = self.text("memory/log.md")
        self.assertIn("## [2026-09-26] supersede | m-old\n- actor: auto-file hook, session sess-A\n"
                      "- reason: replaced by m-new", log)
        self.assertEqual(self.index_lines("m-old"), [])
        # editing the new memory again does nothing more
        self.mem("m-new", ("type: preference", "trust: user-said", "scope: general", "supersedes: m-old"),
                 tool="Edit")
        self.assertEqual(self.text("memory/log.md").count("supersede | m-old"), 1)

    def test_retire_list_of_two_and_unknown_and_junk_ids(self):
        self.mem("o1")
        self.mem("o2")
        out = self.mem("n1", ("type: preference", "trust: user-said", "scope: general",
                              "supersedes: [o1, ghost, ../x, n1, 5, o2]"))
        c = self.ctx(out)
        self.assertEqual(self.fm("memory/insights/o1.md")["status"], "superseded")
        self.assertEqual(self.fm("memory/insights/o2.md")["status"], "superseded")
        self.assertIn("o1 retired", c)
        self.assertIn("o2 retired", c)
        self.assertIn("`supersedes: ghost`: no such memory, check the id", c)
        self.assertNotIn("../x", c)
        self.assertNotIn("n1: no such", c)
        self.assertNotIn("`supersedes: n1`", c)
        self.assertEqual(self.fm("memory/insights/n1.md")["status"], "confirmed")
        self.assertEqual(len(self.index_lines("n1")), 1)

    def test_retire_self_only_changes_nothing(self):
        out = self.mem("s1", ("type: preference", "trust: user-said", "scope: general", "supersedes: s1"))
        self.assertEqual(self.fm("memory/insights/s1.md")["status"], "confirmed")
        self.assertNotIn("retired", self.ctx(out))
        self.assertNotIn("no such memory", self.ctx(out))
        self.assertEqual(len(self.index_lines("s1")), 1)

    def test_retire_skips_old_not_confirmed(self):
        self.mem("c-old", ("type: preference", "trust: user-said", "scope: general", "status: candidate"))
        out = self.mem("c-new", ("type: preference", "trust: user-said", "scope: general", "supersedes: [c-old]"))
        self.assertEqual(self.fm("memory/insights/c-old.md")["status"], "candidate")
        self.assertNotIn("retired", self.ctx(out))
        self.assertNotIn("no such memory", self.ctx(out))

    def test_retire_agent_written_old_by_agent_and_by_user(self):
        self.mem("a-old", ("type: preference", "trust: agent-written", "scope: general"))
        self.mem("a-new", ("type: preference", "trust: agent-written", "scope: general", "supersedes: [a-old]"))
        self.assertEqual(self.fm("memory/insights/a-old.md")["status"], "superseded")
        self.mem("b-old", ("type: preference", "trust: agent-written", "scope: general"))
        self.mem("b-new", ("type: preference", "trust: user-said", "scope: general", "supersedes: [b-old]"))
        self.assertEqual(self.fm("memory/insights/b-old.md")["status"], "superseded")

    def test_retire_refusal_says_why_and_leaves_old_listed(self):
        self.mem("u-old")
        out = self.mem("u-new", ("type: preference", "trust: external", "scope: general", "supersedes: [u-old]"))
        c = self.ctx(out)
        self.assertIn("memory/insights/u-old.md holds the owner's own words and was not retired: only their "
                      "newer words (trust: user-said) replace it", c)
        self.assertNotIn("u-old retired", c)
        self.assertEqual(self.fm("memory/insights/u-old.md")["status"], "confirmed")
        self.assertEqual(len(self.index_lines("u-old")), 1)
        self.assertNotIn("supersede | u-old", self.text("memory/log.md"))

    def test_unconfirmed_new_does_not_retire(self):
        self.mem("k-old")
        self.mem("k-new", ("type: preference", "trust: user-said", "scope: general", "status: candidate",
                           "supersedes: [k-old]"))
        self.assertEqual(self.fm("memory/insights/k-old.md")["status"], "confirmed")
        self.assertEqual(len(self.index_lines("k-old")), 1)

    def test_retire_old_with_broken_frontmatter_is_left(self):
        self.put("memory/insights/br-old.md", "---\nnot a key line\n---\nBody\n")
        self.put("memory/insights/br2-old.md", "no frontmatter at all\n")
        before = (self.text("memory/insights/br-old.md"), self.text("memory/insights/br2-old.md"))
        out = self.mem("br-new", ("type: preference", "trust: user-said", "scope: general",
                                  "supersedes: [br-old, br2-old]"))
        self.assertEqual((self.text("memory/insights/br-old.md"), self.text("memory/insights/br2-old.md")), before)
        self.assertNotIn("retired", self.ctx(out))
        self.assertNotIn("no such memory", self.ctx(out))

    # ---- _apply_caps ----
    def test_caps_log_note_and_index_line_kept(self):
        self.with_caps_script()
        self.set_caps()
        self.sectioned_index(prefs=18)
        # p1 already carries its own index_line: it must not be overwritten
        p1 = self.root / "memory/insights/p1.md"
        p1.write_text(p1.read_text(encoding="utf-8").replace("status: confirmed",
                                                              "status: confirmed\nindex_line: my own words"),
                      encoding="utf-8")
        out = self.mem("p-new")
        self.assertIn("section cap: p0 left the index (files kept)", self.ctx(out))
        self.assertIn("listed in MEMORY.md", self.ctx(out))
        self.assertEqual(str(self.fm("memory/insights/p0.md")["index_line"]), "old 0")
        self.assertIn("## [2026-09-26] review | MEMORY.md section caps: moved out of the index "
                      "(insight files kept) - ## Preferences: p0", self.text("memory/log.md"))
        self.assertEqual(self.index_lines("p0"), [])
        self.assertEqual(len(self.index_lines("p1")), 1)
        self.assertEqual(str(self.fm("memory/insights/p1.md")["index_line"]), "my own words")
        # an insight whose file is gone leaves the index without an edit
        self.assertTrue((self.root / "memory/insights/p0.md").is_file())

    def test_caps_two_moves_name_both_and_missing_insight_is_not_created(self):
        self.with_caps_script()
        self.set_caps()
        self.sectioned_index(prefs=19)
        (self.root / "memory/insights/p0.md").unlink()
        out = self.mem("p-new")
        c = self.ctx(out)
        self.assertIn("section cap: p0, p1 left the index (files kept)", c)
        self.assertFalse((self.root / "memory/insights/p0.md").exists())
        self.assertEqual(self.index_lines("p0"), [])
        self.assertEqual(self.index_lines("p1"), [])
        self.assertIn("## Preferences: p0, p1", self.text("memory/log.md"))

    def test_no_caps_script_no_section_cap_note(self):
        self.sectioned_index(prefs=3)
        out = self.mem("p-new")
        self.assertNotIn("section cap", self.ctx(out))
        self.assertIn("listed in MEMORY.md", self.ctx(out))
        self.assertEqual(len(self.index_lines("p-new")), 1)
        self.assertEqual(len(self.index_lines("p0")), 1)

    def test_caps_not_over_no_note(self):
        self.with_caps_script()
        self.set_caps()
        self.sectioned_index(prefs=3)
        out = self.mem("p-new")
        self.assertNotIn("section cap", self.ctx(out))
        self.assertNotIn("section caps", self.text("memory/log.md"))
        self.assertIn("listed in MEMORY.md; logged.", self.ctx(out))
        self.assertEqual(len(self.index_lines("p-new")), 1)
        self.assertEqual(len(self.lines_with("memory/log.md", "p-new")), 1)

    # ---- file_memory ----
    def test_memory_unreadable_and_missing_frontmatter(self):
        out = self.raw_mem("bad-1", "---\nthis is not a key line\n---\nBody\n")
        c = self.ctx(out)
        self.assertIn("memory/insights/bad-1.md: frontmatter not readable (", c)
        self.assertIn("). Fix it: the memory is not listed yet.", c)
        self.assertEqual(self.index_lines("bad-1"), [])
        self.assertEqual(self.lines_with("memory/log.md", "bad-1"), [])
        out = self.raw_mem("bad-2", "Just text.\n")
        self.assertIn("memory/insights/bad-2.md: no frontmatter. Add type, trust and scope: the memory is not "
                      "listed yet.", self.ctx(out))
        self.assertEqual(self.index_lines("bad-2"), [])
        self.assertEqual(self.text("memory/insights/bad-2.md"), "Just text.\n")

    def test_memory_filled_note_line_format_and_log_entry(self):
        out = self.mem("f-001")
        c = self.ctx(out)
        self.assertIn("memory/insights/f-001.md: filled in: id, status, confidence, sources, created_at, "
                      "reviewed_at, review_due_at, sensitivity; listed in MEMORY.md; logged. "
                      "Nothing else to do for this memory (read the file again before editing it).", c)
        self.assertEqual(self.index_lines("f-001"),
                         ["- [f-001](insights/f-001.md) — preference · user-said — Prefers tea. — 2026-12-25"])
        self.assertIn("## [2026-09-26] write | f-001\n- actor: model, session sess-A (auto-file hook)\n"
                      "- trust: user-said", self.text("memory/log.md"))
        self.assertNotIn("not listed", self.text("memory/log.md").split("write | f-001")[1])
        # a repeat with nothing to do says nothing
        again = self.wrote(self.root / "memory/insights/f-001.md", tool="Edit")
        self.assertEqual(self.ctx(again), "")

    def test_memory_complete_file_no_fill_suffix(self):
        lines = ("id: g-001", "type: preference", "trust: user-said", "scope: general", "status: confirmed",
                 "confidence: high", "sources: [manual:x]", "created_at: 2026-09-01", "reviewed_at: 2026-09-01",
                 "review_due_at: 2026-12-01", "sensitivity: internal")
        out = self.mem("g-001", lines)
        c = self.ctx(out)
        self.assertEqual(c.strip().split(": ", 1)[1].split(" (read")[0],
                         "listed in MEMORY.md; logged. Nothing else to do for this memory.")
        self.assertNotIn("filled in", c)
        self.assertNotIn("read the file again", c)
        self.assertTrue(self.index_lines("g-001")[0].endswith("— 2026-12-01"))

    def test_memory_bad_type_id_and_fix_wording(self):
        out = self.mem("t-bad", ("type: gadget", "trust: user-said", "scope: general", "id: other"))
        c = self.ctx(out)
        self.assertIn("`type: gadget` is not a memory type: use one of constraint, context, decision-pointer, "
                      "learning, pattern, preference, risk", c)
        self.assertIn("`id: other` differs from the file name t-bad: make them the same", c)
        self.assertIn("Fix what is named above", c)
        self.assertNotIn("Nothing else to do", c)
        self.assertEqual(self.fm("memory/insights/t-bad.md")["id"], "other")

    def test_memory_id_mismatch_alone_is_not_a_fix(self):
        out = self.mem("t-id", ("id: another", "type: preference", "trust: user-said", "scope: general"))
        c = self.ctx(out)
        self.assertIn("`id: another` differs from the file name t-id", c)
        self.assertIn("Nothing else to do for this memory", c)

    def test_memory_not_listed_reasons_in_note_and_log(self):
        cases = (("n-cand", ("type: preference", "trust: user-said", "scope: general", "status: candidate"),
                  "status candidate"),
                 ("n-res", ("type: preference", "trust: user-said", "scope: general", "sensitivity: restricted"),
                  "restricted"),
                 ("n-trust", ("type: preference", "scope: general"), "no trust"),
                 ("n-risk", ("type: risk", "trust: user-said", "scope: general"),
                  "no MEMORY.md section for type risk"))
        self.sectioned_index()
        for id_, lines, why in cases:
            out = self.mem(id_, lines)
            self.assertEqual(self.index_lines(id_), [], id_)
            self.assertIn(f"- not listed: {why}", self.text("memory/log.md").split(f"write | {id_}")[1], id_)
        # listed first, then edited out: the note says why
        self.mem("n-late")
        out = self.mem("n-late", ("type: preference", "trust: user-said", "scope: general", "status: expired"),
                       tool="Edit")
        self.assertIn("taken out of MEMORY.md (status expired)", self.ctx(out))
        # never listed: no "taken out" note
        out = self.mem("n-never", ("type: preference", "trust: user-said", "scope: general", "sensitivity: restricted"))
        self.assertNotIn("taken out of MEMORY.md", self.ctx(out))

    def test_memory_bad_status_and_trust_notes(self):
        out = self.mem("v-1", ("type: preference", "trust: user-said", "scope: general", "status: weird"))
        c = self.ctx(out)
        self.assertIn("`status: weird` is not valid: a memory is written `confirmed` "
                      "(memory_lint allows confirmed, superseded, expired)", c)
        self.assertIn("Fix what is named above", c)
        out = self.mem("v-2", ("type: preference", "trust: bogus", "scope: general"))
        c = self.ctx(out)
        self.assertIn("`trust` is missing or wrong: set user-said (the owner's own words), agent-written or "
                      "external; it is listed once it has one", c)
        self.assertIn("Fix what is named above", c)
        self.assertEqual(self.index_lines("v-2"), [])
        # a valid status or trust says nothing about it
        out = self.mem("v-3", ("type: preference", "trust: user-said", "scope: general", "status: superseded"))
        self.assertNotIn("is not valid", self.ctx(out))
        self.assertNotIn("`trust` is missing", self.ctx(out))

    def test_memory_late_fix_gets_listed_and_reviewed_once(self):
        self.mem("l-1", ("type: preference", "trust: user-said", "scope: general", "status: candidate"))
        self.assertEqual(self.index_lines("l-1"), [])
        out = self.mem("l-1", ("type: preference", "trust: user-said", "scope: general", "status: confirmed"),
                       tool="Edit")
        self.assertEqual(len(self.index_lines("l-1")), 1)
        self.assertIn("listed in MEMORY.md", self.ctx(out))
        log = self.text("memory/log.md")
        self.assertIn("## [2026-09-26] review | l-1\n- actor: auto-file hook, session sess-A\n"
                      "- reason: now confirmed and listed", log)
        self.assertEqual(log.count("write | l-1"), 1)
        self.assertNotIn("logged", self.ctx(out))
        self.mem("l-1", ("type: preference", "trust: user-said", "scope: general", "status: confirmed"),
                 tool="Edit")
        self.assertEqual(self.text("memory/log.md").count("review | l-1"), 1)
        self.assertEqual(len(self.index_lines("l-1")), 1)

    def test_memory_line_taken_out_stays_out(self):
        self.mem("o-1")
        idx = self.root / "memory/MEMORY.md"
        idx.write_text("".join(l + "\n" for l in idx.read_text(encoding="utf-8").splitlines()
                               if "insights/o-1.md" not in l), encoding="utf-8")
        out = self.mem("o-1", tool="Edit")
        self.assertEqual(self.index_lines("o-1"), [])
        self.assertNotIn("listed in MEMORY.md", self.ctx(out))
        # a memory with its own index_line is not given another line
        self.mem("o-2", ("type: preference", "trust: user-said", "scope: general", "index_line: kept short"))
        self.assertEqual(self.index_lines("o-2"), [])

    def test_memory_logged_before_but_not_as_not_listed_stays_unlisted(self):
        self.put("memory/log.md", self.text("memory/log.md").rstrip("\n")
                 + "\n\n## [2026-09-01] write | q-1\n- actor: model\n- trust: user-said\n")
        out = self.mem("q-1")
        self.assertEqual(self.index_lines("q-1"), [])
        self.assertNotIn("logged", self.ctx(out))
        self.assertEqual(self.text("memory/log.md").count("| q-1"), 1)

    def test_memory_no_sections_listed_at_end_and_sections_place(self):
        self.put("memory/MEMORY.md", "# Memory index\n\n- [x](insights/x.md) — preference · user-said — x — 2027-01-01\n")
        self.mem("ctx-1", ("type: context", "trust: user-said", "scope: general"))
        self.assertEqual(len(self.index_lines("ctx-1")), 1)
        self.assertTrue(self.text("memory/MEMORY.md").index("insights/ctx-1.md")
                        > self.text("memory/MEMORY.md").index("insights/x.md"))

    def test_memory_summary_prefers_description_then_title(self):
        self.mem("sm-1", ("type: preference", "trust: user-said", "scope: general", "description: Short desc",
                          "title: A title"))
        self.assertIn("— Short desc —", self.index_lines("sm-1")[0])
        self.mem("sm-2", ("type: preference", "trust: user-said", "scope: general", "title: A title"))
        self.assertIn("— A title —", self.index_lines("sm-2")[0])
        self.mem("sm-3", ("type: preference", "trust: user-said", "scope: general"), body="\n\n")
        self.assertIn("— sm-3 —", self.index_lines("sm-3")[0])

    def test_drop_index_line_first_line_indented_stays(self):
        import auto_file
        self.assertEqual(auto_file.drop_index_line("  indented first\n- [b](insights/b.md) — y\n", "a"),
                         "  indented first\n- [b](insights/b.md) — y\n")
        self.assertEqual(auto_file.drop_index_line("  indented first\n- [a](insights/a.md) — y\n", "a"),
                         "  indented first\n")

    def test_caps_move_of_insight_that_already_has_index_line(self):
        self.with_caps_script()
        self.set_caps()
        self.sectioned_index(prefs=18)
        p0 = self.root / "memory/insights/p0.md"
        p0.write_text(p0.read_text(encoding="utf-8").replace("status: confirmed",
                                                              "status: confirmed\nindex_line: my own words"),
                      encoding="utf-8")
        out = self.mem("p-new")
        self.assertIn("section cap: p0 left the index (files kept)", self.ctx(out))
        self.assertEqual(self.index_lines("p0"), [])
        self.assertEqual(str(self.fm("memory/insights/p0.md")["index_line"]), "my own words")
        self.assertEqual(len(self.index_lines("p-new")), 1)

    def test_caps_broken_config_does_not_stop_the_memory(self):
        self.with_caps_script()
        self.set_caps('"many"')
        self.sectioned_index(prefs=3)
        out = self.mem("p-new")
        self.assertIn("listed in MEMORY.md; logged.", self.ctx(out))
        self.assertNotIn("section cap:", self.ctx(out))
        self.assertEqual(len(self.index_lines("p-new")), 1)
        self.assertEqual(len(self.index_lines("p0")), 1)

    def test_numeric_id_equal_to_file_name_is_no_mismatch(self):
        out = self.mem("123", ("id: 123", "type: preference", "trust: user-said", "scope: general"))
        self.assertNotIn("differs", self.ctx(out))
        out = self.mem("124", ("id: 999", "type: preference", "trust: user-said", "scope: general"))
        self.assertIn("`id: 999` differs from the file name 124", self.ctx(out))

    def test_long_session_id_cut_to_eight_in_supersede_and_review_logs(self):
        sid = "abcdefghijklmn"
        self.mem("ls-old")
        self.mem("ls-new", ("type: preference", "trust: user-said", "scope: general", "supersedes: [ls-old]"),
                 session=sid)
        log = self.text("memory/log.md")
        self.assertIn("supersede | ls-old\n- actor: auto-file hook, session abcdefgh\n", log)
        self.mem("ls-late", ("type: preference", "trust: user-said", "scope: general", "status: candidate"),
                 session=sid)
        self.mem("ls-late", ("type: preference", "trust: user-said", "scope: general"), session=sid, tool="Edit")
        self.assertIn("review | ls-late\n- actor: auto-file hook, session abcdefgh\n", self.text("memory/log.md"))

    def test_unsectioned_index_line_goes_right_after_the_list(self):
        self.put("memory/MEMORY.md", "- [x](insights/x.md) — preference · user-said — x — 2027-01-01\nclosing text\n")
        self.mem("ctx-2", ("type: context", "trust: user-said", "scope: general"))
        t = self.text("memory/MEMORY.md")
        self.assertLess(t.index("insights/ctx-2.md"), t.index("closing text"))

    def test_memory_outside_insights_ignored(self):
        import auto_file
        self.put("memory/other/x.md", "---\ntype: preference\n---\nB\n")
        self.put("memory/insights/sub/x.md", "---\ntype: preference\n---\nB\n")
        self.put("memory/insights/x.txt", "---\ntype: preference\n---\nB\n")
        for rel in ("memory/other/x.md", "memory/insights/sub/x.md", "memory/insights/x.txt",
                    "memory/insights/absent.md"):
            self.assertIsNone(auto_file.file_memory(self.root, self.cfg(), rel, "sess-abcdef12"), rel)
        self.assertEqual(self.text("memory/other/x.md"), "---\ntype: preference\n---\nB\n")

    def test_memory_sources_session_prefix_is_eight_chars(self):
        import auto_file
        self.put("memory/insights/e8.md", "---\ntype: preference\ntrust: user-said\n---\nB\n")
        auto_file.file_memory(self.root, self.cfg(), "memory/insights/e8.md", "abcdefgh12345")
        day = auto_file.now_local(self.cfg()).date().isoformat()
        self.assertIn(f"user-explicit:{day}/abcdefgh]", self.text("memory/insights/e8.md"))
        self.assertIn("session abcdefgh (auto-file hook)", self.text("memory/log.md"))


def load_tests(loader, tests, pattern):
    names = sorted(n for n in MemExtraTests.__dict__ if n.startswith("test_"))
    return unittest.TestSuite(MemExtraTests(n) for n in names)


if __name__ == "__main__":
    unittest.main()
