"""Regression tests for the code review of the save-at-once hooks (round 1, 2026-12-22).

One test per confirmed finding; the locked acceptance tests stay as they are.
"""
from __future__ import annotations

import io
import shutil
import sys
import unittest
import zipfile
import zlib
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent))
import test_hooks as th  # noqa: E402
import observations  # noqa: E402
from test_save_at_once_acceptance import AcceptanceSaveAtOnceTests as Base  # noqa: E402


class SaveAtOnceRound2Tests(Base):
    def with_caps_script(self):
        d = self.root / ".claude/skills/brain-memory/scripts"
        d.mkdir(parents=True, exist_ok=True)
        for n in ("memory_caps.py", "memory_lint.py"):
            shutil.copy2(th.SRC / ".claude/skills/brain-memory/scripts" / n, d / n)

    def sectioned_index(self, prefs=0):
        lines = "".join(f"- [p{i}](insights/p{i}.md) — preference · user-said — old {i} — 2027-01-01\n"
                        for i in range(prefs))
        self.put("memory/MEMORY.md", "# Memory index\n\n## Preferences\n\n" + lines
                 + "\n## Constraints\n\n## Decisions\n\n- [d0](insights/d0.md) — decision-pointer · user-said — d — x\n")
        for i in range(prefs):
            self.put(f"memory/insights/p{i}.md", f"---\nid: p{i}\ntype: preference\ntrust: user-said\n"
                                                  f"status: confirmed\nreviewed_at: 2026-01-{i + 1:02d}\n---\nOld {i}.\n")

    # finding 1: section caps and types without a section
    def test_section_cap_kept_after_a_new_line(self):
        self.with_caps_script()
        cfg = self.root / ".brain/config.md"  # the cap is set here, not taken from the brain the tests run in
        text = cfg.read_text(encoding="utf-8")
        if '"section_caps"' not in text:
            cfg.write_text(text.replace('"memory_context": {',
                                        '"memory_context": {\n    "section_caps": {"Preferences": 18},', 1),
                           encoding="utf-8")
        self.assertIn('"section_caps"', cfg.read_text(encoding="utf-8"))
        self.sectioned_index(prefs=18)  # Preferences capped at 18
        self.mem("p-new")
        idx = self.text("memory/MEMORY.md")
        self.assertEqual(sum(1 for l in idx.splitlines() if "— preference ·" in l), 18)
        self.assertIn("insights/p-new.md", idx)
        self.assertNotIn("insights/p0.md", idx, "the oldest leaves the index")
        self.assertTrue((self.root / "memory/insights/p0.md").is_file(), "its file stays")
        self.assertIn("index_line", self.text("memory/insights/p0.md"))

    def test_context_memory_not_filed_under_decisions(self):
        self.sectioned_index()
        self.mem("c-001", ("trust: user-said", "scope: general"))  # type defaults to context
        self.assertNotIn("insights/c-001.md", self.text("memory/MEMORY.md"))
        self.assertEqual(len(self.lines_with("memory/log.md", "c-001")), 1)

    # finding 4: no trust, or a status memory_lint refuses
    def test_no_trust_not_listed_and_said(self):
        out = self.mem("t-001", ("type: preference", "scope: general"))
        self.assertEqual(self.index_lines("t-001"), [])
        c = self.ctx(out)
        self.assertIn("trust", c)
        self.assertNotIn("Nothing else to do", c)

    def test_draft_status_said(self):
        out = self.mem("s-001", ("type: preference", "trust: user-said", "scope: general", "status: draft"))
        self.assertEqual(self.index_lines("s-001"), [])
        self.assertIn("not valid", self.ctx(out))

    # finding 2: a secret inside a compressed PDF stream
    def test_pdf_with_secret_in_flate_stream_not_copied(self):
        secret = "ghp_" + "a1B2" * 9
        stream = zlib.compress(f"BT /F1 12 Tf ({secret}) Tj ET".encode())
        pdf = (b"%PDF-1.4\n1 0 obj << /Length " + str(len(stream)).encode()
               + b" /Filter /FlateDecode >>\nstream\n" + stream + b"\nendstream\nendobj\n%%EOF\n")
        self.assert_not_kept(self.put("docs/keys.pdf", pdf))
        self.control()

    def test_pdf_without_secret_kept(self):
        stream = zlib.compress(b"BT /F1 12 Tf (Plain budget text) Tj ET")
        pdf = b"%PDF-1.4\nstream\n" + stream + b"\nendstream\n%%EOF\n"
        self.read(self.put("docs/plain.pdf", pdf))
        self.assertEqual(len(self.raw_docs()), 1)

    # finding 5: a refusal is said once per session
    def test_refusal_said_once(self):
        outside = self.b.tmp / "outside.md"
        outside.write_text("Outside text.\n", encoding="utf-8")
        self.assertTrue(self.ctx(self.read(outside)).strip())
        self.assertFalse(self.ctx(self.read(outside)).strip())

    # finding 6: kernel files at the root are not documents
    def test_review_and_restore_not_documents(self):
        for rel in ("REVIEW.md", "RESTORE.md"):
            self.assert_not_kept(self.put(rel, "Kernel text.\n"))
        self.control()

    # finding 3: evidence_level that no longer matches the sources is said
    def test_stale_evidence_level_said(self):
        schema = self.root / ".brain/schema.md"
        schema.write_text("## Folder registry\n\n| `wiki/dom/` | knowledge | x | y |\n", encoding="utf-8")
        self.read(self.put("docs/src.md", "Source text.\n"))
        raw = self.raw_docs()[0].relative_to(self.root).as_posix()
        self.wiki("wiki/dom/topic/p.md", ("title: P",))
        self.assertEqual(str(self.fm("wiki/dom/topic/p.md").get("evidence_level")), "L0")
        t = self.text("wiki/dom/topic/p.md").replace("sources: [inference]", f"sources: [{raw}]")
        (self.root / "wiki/dom/topic/p.md").write_text(t, encoding="utf-8")
        out = self.wrote(self.root / "wiki/dom/topic/p.md", tool="Edit")
        self.assertIn("evidence_level", self.ctx(out))
        self.assertIn("L1", self.ctx(out))

    # finding 8: a cut never makes a prompt longer
    def test_middle_cut_never_longer(self):
        for n in range(100, 200):
            text = "x" * n
            self.assertLessEqual(len(observations.middle_cut(text, 120)), n)

    # finding 7: at the floor the answering tails go first
    def test_digest_at_floor_drops_tails_keeps_every_prompt(self):
        import json
        import tempfile
        with tempfile.TemporaryDirectory() as d:
            paths = []
            for s in range(30):
                rows = []
                for k in range(20):
                    rows.append({"at": "2026-09-26T08:00:00+02:00", "kind": "stop", "text": "Q? " + "t" * 280})
                    rows.append({"at": "2026-09-26T08:00:01+02:00", "kind": "prompt", "text": f"S{s}P{k} " + "w" * 30})
                p = Path(d) / f"s{s}.jsonl"
                p.write_text("\n".join(json.dumps(r) for r in rows) + "\n", encoding="utf-8")
                paths.append(p)
            out = observations.digest(paths, 6000)
            for s in range(30):
                self.assertIn(f"### session s{s} ", out)
                for k in range(20):
                    self.assertIn(f"S{s}P{k} ", out)

    # live use 2026-12-22: the index line took a wrapped body line; the title sums a memory up
    def test_index_line_uses_the_heading(self):
        self.mem("h-001", body="# Tea before noon\n\nOn 2026-12-22 the owner said that tea is\nbetter.\n")
        line = self.index_lines("h-001")[0]
        self.assertIn("— Tea before noon —", line)

    # mutation-tester: shorten keeps 160 characters and marks a cut with one ellipsis
    def test_shorten_boundary_and_mark(self):
        import auto_file
        self.assertEqual(auto_file.shorten("x" * 160), "x" * 160)
        self.assertEqual(auto_file.shorten("x" * 161), "x" * 160 + "…")
        out = auto_file.shorten(" ".join(["word"] * 60))
        self.assertTrue(out.endswith("word…"))
        self.assertLessEqual(len(out), 161)
        self.assertEqual(auto_file.shorten("short text"), "short text")

    # mutation-tester: quote escapes a single quote; plain words stay plain; YAML keywords and numbers are quoted
    def test_quote_escapes_single_quote_and_plain_stays_plain(self):
        import auto_file
        self.assertEqual(auto_file.quote("it's: a test"), "'it''s: a test'")
        self.assertEqual(auto_file.quote("plain words"), "plain words")
        self.assertEqual(auto_file.quote("true"), "'true'")
        self.assertEqual(auto_file.quote("1.5"), "'1.5'")

    # mutation-tester: an edit that expires a listed memory takes it out of MEMORY.md and says so
    def test_edit_to_expired_says_taken_out_of_index(self):
        self.mem("u-001")
        self.assertEqual(len(self.index_lines("u-001")), 1)
        p = self.root / "memory/insights/u-001.md"
        p.write_text(p.read_text(encoding="utf-8").replace("status: confirmed", "status: expired"),
                     encoding="utf-8")
        out = self.wrote(p, tool="Edit")
        self.assertEqual(self.index_lines("u-001"), [])
        self.assertIn("taken out of MEMORY.md", self.ctx(out))

    # mutation-tester: prune_states runs at a prompt; a state older than 30 days goes, a fresh one stays
    def test_prompt_prunes_old_session_state(self):
        import os
        import time
        import auto_file
        import brain_common
        d = auto_file.runtime_dir(self.root, brain_common.load_config(self.root), auto_file.TAG)
        d.mkdir(parents=True, exist_ok=True)
        old, fresh = d / "old-session.json", d / "fresh-session.json"
        for f in (old, fresh):
            f.write_text('{"kept": [], "written": []}\n', encoding="utf-8")
        past = time.time() - 31 * 86400
        os.utime(old, (past, past))
        self.prompt("We decided to use Postgres", "S-prune")
        self.assertFalse(old.exists(), "a state older than 30 days is removed")
        self.assertTrue(fresh.exists(), "a recent state stays")

    # mutation-tester pass 2 (2026-12-22): refusal, heading_first, claims
    # refusal(): documents under inbox/ say so, not just "ignored"
    def test_refusal_inbox_names_inbox(self):
        import auto_file
        self.assertEqual(auto_file.refusal(self.root, "inbox/a.md", b"Plain text.\n", ""), "Git ignores inbox/")
        self.assertIsNone(auto_file.refusal(self.root, "docs/a.md", b"Plain text.\n", ""))

    def test_refusal_git_ignored_and_git_cannot_say(self):
        import auto_file
        self.assertEqual(auto_file.refusal(self.root, "ignored/a.md", b"Plain text.\n", ""), "Git ignores it")
        with mock.patch.object(auto_file, "ignored_by_git", return_value=None):
            self.assertEqual(auto_file.refusal(self.root, "docs/a.md", b"Plain text.\n", ""),
                             "Git could not say whether it is ignored")

    def test_refusal_patient_rules_when_company_profile_present(self):
        import auto_file
        stub = SimpleNamespace(redact=lambda t: t.replace("PAT-1234", "[X]"))
        with mock.patch.object(auto_file, "patient_patterns", stub):
            # clean readable text: kept
            self.assertIsNone(auto_file.refusal(self.root, "docs/a.md", b"Plain text.\n", ""))
            # identifier in the text
            self.assertEqual(auto_file.refusal(self.root, "docs/a.md", b"Visit of PAT-1234.\n", ""),
                             "it holds what looks like a patient identifier")
            # identifier only in what the session showed
            self.assertEqual(auto_file.refusal(self.root, "docs/a.md", b"Plain text.\n", "PAT-1234"),
                             "it holds what looks like a patient identifier")
            # a PDF is never cleared, even when its text could be read
            pdf = b"%PDF-1.4\nstream\nPlain budget text\nendstream\n%%EOF\n"
            self.assertEqual(auto_file.refusal(self.root, "docs/a.pdf", pdf, ""),
                             "it may hold patient identifiers and code cannot read its text")
            # an unreadable docx (not a zip) cannot be cleared
            self.assertEqual(auto_file.refusal(self.root, "docs/a.docx", b"not a zip at all", ""),
                             "it may hold patient identifiers and code cannot read its text")
            # a readable docx with clean text is kept
            buf = io.BytesIO()
            with zipfile.ZipFile(buf, "w") as z:
                z.writestr("word/document.xml", "<w:p><w:t>Plain text</w:t></w:p>")
            self.assertIsNone(auto_file.refusal(self.root, "docs/a.docx", buf.getvalue(), ""))

    def test_heading_first_moves_the_heading_up_once(self):
        import auto_file
        body = "Wrapped first\nline.\n\n# Tea before noon\nMore text.\n"
        self.assertEqual(auto_file.heading_first(body), "Tea before noon\n" + body)
        self.assertEqual(auto_file.heading_first("No heading here.\n"), "No heading here.\n")
        self.assertEqual(auto_file.heading_first("## Sub only\ntext\n"), "## Sub only\ntext\n")

    # claims(): what a reply says it did
    def test_claims_kinds(self):
        import auto_file
        self.assertEqual(auto_file.claims("Noted."), "remember")
        self.assertEqual(auto_file.claims("I'll remember that."), "remember")
        self.assertEqual(auto_file.claims("I've saved it to memory."), "saved")
        self.assertIsNone(auto_file.claims("Here is the plan for tomorrow."))

    def test_claims_question_is_no_claim(self):
        import auto_file
        self.assertIsNone(auto_file.claims("I'll remember this if you confirm?"))
        self.assertEqual(auto_file.claims("I'll remember this if you confirm."), "remember")

    def test_claims_later_note_is_no_claim(self):
        import auto_file
        self.assertIsNone(auto_file.claims("The figures are saved below."))
        self.assertIsNone(auto_file.claims("The figures are saved earlier in the text."))
        self.assertEqual(auto_file.claims("The figures are saved."), "saved")

    def test_claims_not_forget_is_a_claim_and_later_note_window(self):
        import auto_file
        # "not forget" is a promise to remember: the word "not" inside the match is not a negation
        self.assertEqual(auto_file.claims("I'll not forget that."), "remember")
        # a "saved below" 14 characters after the claim ends is a separate remark, outside the 24-character window
        self.assertEqual(auto_file.claims("I've saved it, honestly saved below"), "saved")
        # and right after the claim it is a pointer, not a claim
        self.assertIsNone(auto_file.claims("I've saved below"))

    def test_claims_negation_reaches_forty_characters_back(self):
        import auto_file
        self.assertIsNone(auto_file.claims("I never said I've saved it."))
        self.assertEqual(auto_file.claims("No problem. I've saved it."), "saved")
        self.assertEqual(auto_file.claims("I never think about things in the long term today so I've saved it."),
                         "saved")

    # mutation-tester pass 3 (2026-12-22): candidate, keep_document, file_page, check_turn
    def cfg(self):
        import brain_common
        return brain_common.load_config(self.root)

    # ---- candidate ----
    def test_candidate_shapes(self):
        import auto_file
        cfg, root = self.cfg(), self.root
        c = lambda p, w=(): auto_file.candidate(root, cfg, p, list(w))  # noqa: E731
        self.assertEqual(c(str(root / "docs/a.md")), "docs/a.md")
        self.assertEqual(c(str(root / "docs/A.MD")), "docs/A.MD")
        self.assertIsNone(c(str(root / "docs/a.py")))
        self.assertIsNone(c(""))
        self.assertIsNone(c(None))
        self.assertIsNone(c(5))
        self.assertIsNone(c(str(root.parent / "elsewhere.md")))
        self.assertIsNone(c(str(root / "docs/a.md"), ["docs/a.md"]))
        self.assertEqual(c(str(root / "docs/a.md"), ["docs/b.md"]), "docs/a.md")
        self.assertIsNone(c(str(root / "docs/.hid/a.md")))
        self.assertIsNone(c(str(root / ".hid/a.md")))
        self.assertIsNone(c(str(root / "docs/.a.md")))

    def test_candidate_root_files(self):
        import auto_file
        cfg, root = self.cfg(), self.root
        c = lambda p: auto_file.candidate(root, cfg, str(root / p), [])  # noqa: E731
        self.assertEqual(c("notes.md"), "notes.md")
        self.assertIsNone(c("README.md"))
        self.assertIsNone(c("Readme.MD"))
        self.assertIsNone(c("changelog.txt"))

    def test_candidate_own_layers_and_skip(self):
        import auto_file
        self.cfg_set(skip=["docs/private", "docs/one.md"])
        cfg, root = self.cfg(), self.root
        c = lambda p: auto_file.candidate(root, cfg, str(root / p), [])  # noqa: E731
        for layer in ("memory", "wiki", "raw", "journal", "projects", "reports", "audits"):
            self.assertIsNone(c(f"{layer}/x/a.md"), layer)
        self.assertIsNone(c("docs/private/a.md"))
        self.assertIsNone(c("docs/private/deep/a.md"))
        self.assertEqual(c("docs/privatex/a.md"), "docs/privatex/a.md")
        self.assertIsNone(c("docs/one.md"))
        self.assertEqual(c("docs/one.md.md"), "docs/one.md.md")

    def test_candidate_nested_repo_and_authored(self):
        import auto_file
        cfg, root = self.cfg(), self.root
        (root / "docs/proj/.git").mkdir(parents=True)
        (root / "docs/proj/sub").mkdir()
        self.assertIsNone(auto_file.candidate(root, cfg, str(root / "docs/proj/sub/a.md"), []))
        self.assertIsNone(auto_file.candidate(root, cfg, str(root / "docs/proj/a.md"), []))
        self.assertEqual(auto_file.candidate(root, cfg, str(root / "docs/other/a.md"), []), "docs/other/a.md")
        ap = auto_file._authored_path(root)
        ap.parent.mkdir(parents=True, exist_ok=True)
        ap.write_text("docs/mine.md\n", encoding="utf-8")
        self.assertIsNone(auto_file.candidate(root, cfg, str(root / "docs/mine.md"), []))

    # ---- keep_document ----
    def test_keep_document_none_results_are_pairs(self):
        import auto_file
        cfg, root = self.cfg(), self.root
        self.assertEqual(auto_file.keep_document(root, cfg, "docs/missing.md"), (None, None))
        self.put("docs/a.md", "Alpha notes.\n")
        raw, said = auto_file.keep_document(root, cfg, "docs/a.md")
        self.assertIsNotNone(raw)
        self.assertEqual(auto_file.keep_document(root, cfg, "docs/a.md"), (None, None))  # same content
        self.put("docs/b.md", "Beta notes.\n")
        with mock.patch.object(auto_file, "_write_new", return_value=False):
            self.assertEqual(auto_file.keep_document(root, cfg, "docs/b.md"), (None, None))
        with mock.patch.object(auto_file, "atomic_write", side_effect=OSError("disk")):
            self.assertEqual(auto_file.keep_document(root, cfg, "docs/b.md"), (None, None))
        with mock.patch.object(auto_file, "atomic_write", return_value=False):
            self.assertEqual(auto_file.keep_document(root, cfg, "docs/b.md"), (None, None))
        self.assertEqual(len(self.raw_docs()), 1, "a copy without its record is removed")

    def test_keep_document_series_and_version_names(self):
        import auto_file
        cfg, root = self.cfg(), self.root
        day = auto_file.now_local(cfg).strftime("%Y%m%d")
        self.put("docs/plan.md", "v1\n")
        r1, _ = auto_file.keep_document(root, cfg, "docs/plan.md")
        self.assertEqual(r1, f"raw/owner/plan/src-{day}-plan.md")
        self.put("docs/plan.md", "v2\n")
        r2, _ = auto_file.keep_document(root, cfg, "docs/plan.md")
        self.assertEqual(r2, f"raw/owner/plan/src-{day}-plan-2.md")
        self.put("docs/plan.md", "v3\n")
        r3, _ = auto_file.keep_document(root, cfg, "docs/plan.md")
        self.assertEqual(r3, f"raw/owner/plan/src-{day}-plan-3.md")
        self.put("other/plan.md", "another document\n")
        r4, _ = auto_file.keep_document(root, cfg, "other/plan.md")
        # the series folder is plan-2; its id src-<day>-plan-2 is taken by version 2 above, so the id moves on
        self.assertEqual(r4, f"raw/owner/plan-2/src-{day}-plan-2-2.md")
        self.put("third/plan.md", "yet another\n")
        r5, _ = auto_file.keep_document(root, cfg, "third/plan.md")
        self.assertEqual(r5, f"raw/owner/plan-3/src-{day}-plan-3-2.md")
        self.put("fresh/memo.md", "m1\n")
        r6, _ = auto_file.keep_document(root, cfg, "fresh/memo.md")
        self.put("fresh2/memo.md", "m2\n")
        r7, _ = auto_file.keep_document(root, cfg, "fresh2/memo.md")
        self.put("fresh3/memo.md", "m3\n")
        r8, _ = auto_file.keep_document(root, cfg, "fresh3/memo.md")
        self.assertEqual((r6, r7, r8), (f"raw/owner/memo/src-{day}-memo.md", f"raw/owner/memo-2/src-{day}-memo-2.md",
                                        f"raw/owner/memo-3/src-{day}-memo-3.md"))

    def test_keep_document_taken_id_or_file_moves_the_name_on(self):
        import auto_file
        cfg, root = self.cfg(), self.root
        day = auto_file.now_local(cfg).strftime("%Y%m%d")
        # a file already holds the first name in the folder, but no record names that id
        folder = root / "raw/owner/memo"
        folder.mkdir(parents=True)
        (folder / f"src-{day}-memo.txt").write_text("stray\n", encoding="utf-8")
        self.put("docs/memo.md", "memo text\n")
        raw, _ = auto_file.keep_document(root, cfg, "docs/memo.md")
        self.assertEqual(raw, f"raw/owner/memo-2/src-{day}-memo-2.md")
        # a record holds the id of the first name (other series), no file in this folder
        self.put("raw/owner/zz/src-%s-note.meta.md" % day,
                 "---\nid: src-%s-note\norigin: elsewhere.md\nsha256: 00\n---\n" % day)
        self.put("docs/note.md", "note text\n")
        raw, _ = auto_file.keep_document(root, cfg, "docs/note.md")
        self.assertEqual(raw, f"raw/owner/note/src-{day}-note-2.md")

    def test_candidate_registered_schema_folder_is_not_a_document_folder(self):
        import auto_file
        self.put(".brain/schema.md", "## Folder registry\n\n| Folder | Role |\n|---|---|\n"
                                     "| `clients/` | registered first-level folder |\n"
                                     "| `wiki/topics/` | a wiki domain |\n")
        cfg, root = self.cfg(), self.root
        self.assertIsNone(auto_file.candidate(root, cfg, str(root / "clients/a.md"), []))
        self.assertEqual(auto_file.candidate(root, cfg, str(root / "topics/a.md"), []), "topics/a.md")

    # ---- file_page ----
    def fp(self, rel, text, schema=True):
        import auto_file
        if schema:
            self.put(".brain/schema.md", "## Folder registry\n\n| Folder | Role |\n|---|---|\n"
                                         "| `wiki/topics/` | a wiki domain |\n")
        self.put(rel, text)
        return auto_file.file_page(self.root, self.cfg(), rel, "sess-abcdef12")

    def test_file_page_unreadable_frontmatter_is_said_not_indexed(self):
        out = self.fp("wiki/notes/bad.md", "---\nthis is not a key line\n---\nBody\n")
        self.assertTrue(out.startswith("wiki/notes/bad.md: frontmatter not readable ("), out)
        self.assertTrue(out.endswith("). Fix it: the page is not in the index yet."), out)
        self.assertEqual(self.lines_with("wiki/index.md", "bad.md"), [])

    def test_file_page_bare_page_gets_frontmatter_and_keeps_body(self):
        body = "# Bare Title\nText line.\n"
        out = self.fp("wiki/notes/bare-one.md", body)
        t = self.text("wiki/notes/bare-one.md")
        self.assertTrue(t.startswith("---\nid: bare-one\n"), t)
        self.assertTrue(t.endswith("\n---\n" + body), t)
        self.assertEqual(self.fm("wiki/notes/bare-one.md")["title"], "Bare Title")
        self.assertIn("listed in wiki/index.md", out)
        self.assertTrue(out.endswith(" (read the file again before editing it)."), out)
        self.assertEqual(len(self.lines_with("wiki/index.md", "[Bare Title](notes/bare-one.md)")), 1)
        # title from the file name when no heading and no title; a blank title counts as none
        self.fp("wiki/notes/no-head.md", "---\ntitle: \"  \"\n---\nJust text.\n")
        self.assertEqual(len(self.lines_with("wiki/index.md", "[no head](notes/no-head.md)")), 1)

    def test_file_page_registered_domain_fields_and_notes(self):
        out = self.fp("wiki/topics/p-one.md", "---\ntitle: P One\n---\nText.\n")
        f = self.fm("wiki/topics/p-one.md")
        self.assertEqual(str(f["domain"]), "['topics']")
        self.assertEqual(f["evidence_level"], "L0")
        self.assertIn("wiki/topics/ has no README.md (type: category): write it", out)
        self.assertIn("no source was named, so it counts as inference", out)
        self.put("wiki/topics/README.md", "x\n")
        out = self.fp("wiki/topics/p-two.md", "---\ntitle: P Two\nsources: [raw/owner/x/x.md]\n---\nText.\n")
        self.assertNotIn("README", out)
        self.assertNotIn("inference", out)
        # an unregistered domain is said; a page directly in wiki/ or in a registered domain is not
        out = self.fp("wiki/other/p.md", "---\ntitle: P\nsources: [manual:x]\n---\nT.\n")
        self.assertIn("wiki/other/ is not in .brain/schema.md § Folder registry", out)
        self.assertNotIn("domain", self.fm("wiki/other/p.md"))
        out = self.fp("wiki/top.md", "---\ntitle: Top\nsources: [manual:x]\n---\nT.\n")
        self.assertNotIn("Folder registry", out or "")
        self.assertNotIn("README", out or "")
        # no registry at all: nothing is said about folders
        (self.root / ".brain/schema.md").unlink()
        out = self.fp("wiki/free/p.md", "---\ntitle: P\nsources: [manual:x]\n---\nT.\n", schema=False)
        self.assertNotIn("Folder registry", out)
        self.assertNotIn("README", out)

    def test_file_page_evidence_level_judged_like_wiki_lint(self):
        self.put("raw/owner/x/x.meta.md", "---\nid: x\nauthority: L1\n---\n")
        out = self.fp("wiki/topics/ev.md", "---\ntitle: Ev\nsources: [raw/owner/x/x.md]\nevidence_level: L3\n---\nT.\n")
        self.assertIn("`evidence_level: L3` but its sources give L1: set it to L1", out)
        out = self.fp("wiki/topics/ev2.md", "---\ntitle: Ev\nsources: [raw/owner/x/x.md]\nevidence_level: L1\n---\nT.\n")
        self.assertNotIn("evidence_level", out or "")
        out = self.fp("wiki/topics/ev3.md", "---\ntitle: Ev\nsources: [raw/owner/none/n.md]\nevidence_level: L3\n---\nT.\n")
        self.assertNotIn("evidence_level", out or "", "cited raw without a record counts as L0 and is not judged")
        out = self.fp("wiki/topics/ev4.md", "---\ntitle: Ev\nsources: [manual:x]\nevidence_level: L3\n---\nT.\n")
        self.assertIn("but its sources give L0: set it to L0", out)

    def test_file_page_index_line_shapes_and_not_listed_states(self):
        self.fp("wiki/notes/two src.md", "---\ntitle: Two\nsources: [manual:a, manual:b]\ndescription: Short desc\n---\nT.\n")
        line = self.lines_with("wiki/index.md", "Two")[0]
        self.assertEqual(line, "- [Two](<notes/two src.md>) — Short desc — emergent — 2 sources")
        self.fp("wiki/notes/one.md", "---\ntitle: One\nsources: manual:a\n---\nT.\n")
        self.assertEqual(self.lines_with("wiki/index.md", "[One]"), ["- [One](notes/one.md) — T. — emergent — 1 source"])
        for st in ("deprecated", "archived"):
            self.fp(f"wiki/notes/{st}.md", f"---\ntitle: {st}\nstatus: {st}\n---\nT.\n")
            self.assertEqual(self.lines_with("wiki/index.md", f"notes/{st}.md"), [], st)
        self.assertEqual(len(self.lines_with("wiki/log.md", "deprecated")), 1, "still logged")

    def test_file_page_non_pages_missing_and_explicit_inference_and_non_domain_evidence(self):
        import auto_file
        self.put("wiki/notes/README.md", "Plain text.\n")
        self.assertIsNone(auto_file.file_page(self.root, self.cfg(), "wiki/notes/README.md", "sess-abcdef12"))
        self.assertEqual(self.text("wiki/notes/README.md"), "Plain text.\n")
        self.assertIsNone(auto_file.file_page(self.root, self.cfg(), "wiki/notes/absent.md", "sess-abcdef12"))
        out = self.fp("wiki/topics/ex.md", "---\ntitle: Ex\nsources: [inference]\n---\nT.\n")
        self.assertNotIn("no source was named", out)
        self.assertNotIn("Folder registry", out)
        self.put("raw/owner/x/x.meta.md", "---\nid: x\nauthority: L1\n---\n")
        out = self.fp("wiki/notes/nd.md", "---\ntitle: Nd\nsources: [raw/owner/x/x.md]\nevidence_level: L3\n---\nT.\n")
        self.assertNotIn("evidence_level", out or "", "a page outside a registered domain is not judged on it")

    def test_file_page_log_entry_names_sources_and_session(self):
        self.fp("wiki/notes/lg.md", "---\ntitle: Lg\nsources: [manual:a, manual:b]\n---\nT.\n")
        entry = self.text("wiki/log.md")
        self.assertIn("write | lg\n- by: model, session sess-abc (auto-file hook)\n- sources: manual:a, manual:b", entry)

    # ---- check_turn ----
    def test_check_turn_claim_kinds_against_what_was_written(self):
        import auto_file
        cfg, root = self.cfg(), self.root
        P, W = self.P(), self.W
        ct = lambda msg, entries: auto_file.check_turn(root, cfg, self.ev(msg, "K1"), entries)  # noqa: E731
        self.assertIsNotNone(ct("I've saved it.", [P]))
        self.assertIsNone(ct("I've saved it.", [P, W("Write", "docs/x.txt")]))
        self.assertIsNotNone(ct("I've noted that.", [P, W("Write", "docs/x.txt")]))
        self.assertIsNone(ct("I've noted that.", [P, W("Write", "memory/insights/x.md")]))
        self.assertIsNotNone(ct("I've noted that.", [P, W("Write", "memory/insights/x.md", failed=True)]))

    def test_check_turn_last_prompt_is_the_boundary_even_as_last_entry(self):
        import auto_file
        cfg, root = self.cfg(), self.root
        auto_file.save_state(root, cfg, "T6", {"kept": [{"raw": "raw/owner/a/a.md"}], "written": []})
        out = auto_file.check_turn(root, cfg, self.ev(None, "T6"),
                                   [self.P(), self.W("Write", "wiki/notes/p.md"), self.P()])
        self.assertIsNotNone(out, "the page was written before the last prompt")

    def test_check_turn_eleven_documents_say_one_more(self):
        import auto_file
        cfg, root = self.cfg(), self.root
        kept = [{"raw": f"raw/owner/d{i}/x{i}.md"} for i in range(11)]
        auto_file.save_state(root, cfg, "L11", {"kept": kept, "written": []})
        out = auto_file.check_turn(root, cfg, self.ev(None, "L11"), [self.P()])
        self.assertIn("x9.md and 1 more.", out)
        self.assertNotIn("x10.md", out)

    def ev(self, msg=None, sid="T1"):
        d = {"session_id": sid}
        if msg is not None:
            d["last_assistant_message"] = msg
        return d

    @staticmethod
    def P():
        return {"kind": "prompt", "text": "hi"}

    @staticmethod
    def W(tool, target, failed=False):
        return {"kind": "tool", "tool": tool, "target": target, "failed": failed}

    def test_check_turn_reason_text_and_frame(self):
        import auto_file
        out = auto_file.check_turn(self.root, self.cfg(), self.ev("I've noted that."), [self.P()])
        self.assertTrue(out.startswith("[brain save-check; state data] Your reply says something was noted"))
        self.assertTrue(out.endswith(auto_file.LAST_MESSAGE))
        self.assertIsNone(auto_file.check_turn(self.root, self.cfg(), self.ev("Here is the plan."), [self.P()]))
        # no prompt in the entries: nothing to judge
        self.assertIsNone(auto_file.check_turn(self.root, self.cfg(), self.ev("I've noted that."), []))
        # a non-string reply is no claim
        self.assertIsNone(auto_file.check_turn(self.root, self.cfg(), self.ev(None), [self.P()]))

    def test_check_turn_wiki_page_write_marks_kept_and_pending_asked(self):
        import auto_file
        cfg, root = self.cfg(), self.root
        kept = [{"raw": f"raw/owner/d{i}/x{i}.md"} for i in range(3)]
        auto_file.save_state(root, cfg, "T2", {"kept": [dict(k) for k in kept], "written": []})
        entries = [self.P(), self.W("Write", "wiki/notes/p.md")]
        self.assertIsNone(auto_file.check_turn(root, cfg, self.ev(None, "T2"), entries))
        for e in (self.W("Write", "wiki/notes/p.md", failed=True), self.W("Read", "wiki/notes/p.md"),
                  self.W("Write", "wiki/notes/README.md"), self.W("Write", "docs/p.md")):
            auto_file.save_state(root, cfg, "T3", {"kept": [dict(k) for k in kept], "written": []})
            out = auto_file.check_turn(root, cfg, self.ev(None, "T3"), [self.P(), e])
            self.assertIsNotNone(out, e)
            self.assertFalse(any(k.get("page") for k in auto_file.load_state(root, cfg, "T3")["kept"]))
        # a page written before the last prompt does not count
        auto_file.save_state(root, cfg, "T4", {"kept": [dict(kept[0])], "written": []})
        self.assertIsNotNone(auto_file.check_turn(root, cfg, self.ev(None, "T4"),
                                                  [self.W("Write", "wiki/notes/p.md"), self.P()]))

    def test_check_turn_lists_ten_documents_and_counts_the_rest_once(self):
        import auto_file
        cfg, root = self.cfg(), self.root
        for n, tail in ((10, None), (12, "and 2 more")):
            kept = [{"raw": f"raw/owner/d{i}/x{i}.md"} for i in range(n)]
            auto_file.save_state(root, cfg, f"L{n}", {"kept": kept, "written": []})
            out = auto_file.check_turn(root, cfg, self.ev(None, f"L{n}"), [self.P()])
            self.assertIn("raw/owner/d9/x9.md", out)
            self.assertNotIn("raw/owner/d10/x10.md", out)
            self.assertIn("raw/owner/d0/x0.md, raw/owner/d1/x1.md", out)
            if tail:
                self.assertIn("x9.md and 2 more.", out)
            else:
                self.assertNotIn(" more", out)
            self.assertIn("File the useful points in wiki/<topic>/<page>.md", out)
            self.assertTrue(all(k.get("asked") for k in auto_file.load_state(root, cfg, f"L{n}")["kept"]))
            self.assertIsNone(auto_file.check_turn(root, cfg, self.ev(None, f"L{n}"), [self.P()]))

    def test_check_turn_asked_and_page_documents_not_listed_and_reasons_join(self):
        import auto_file
        cfg, root = self.cfg(), self.root
        auto_file.save_state(root, cfg, "T5", {"kept": [{"raw": "raw/owner/a/a.md", "asked": True},
                                                       {"raw": "raw/owner/b/b.md", "page": True},
                                                       {"raw": "raw/owner/c/c.md"}], "written": []})
        out = auto_file.check_turn(root, cfg, self.ev("I've noted that.", "T5"), [self.P()])
        self.assertIn("raw/owner/c/c.md", out)
        self.assertNotIn("raw/owner/a/a.md", out)
        self.assertNotIn("raw/owner/b/b.md", out)
        self.assertIn("will not know it. Write it now", out)
        self.assertIn("the owner's last message".replace("the owner", "owner"), out)
        self.assertIn("not saved. Read in this session and kept", out)

    # release eval 0.3.75 (2026-12-22): fillers as the last answer (N6-B, P2-B-3)
    def test_personal_layer_files_are_not_documents(self):
        import auto_file
        cfg, root = self.cfg(), self.root
        for p in ("personal/tasks.md", "personal/career/applications.md", "personal/cv.pdf"):
            self.assertIsNone(auto_file.candidate(root, cfg, str(root / p), []), p)
        self.assertEqual(auto_file.candidate(root, cfg, str(root / "personals/a.md"), []), "personals/a.md")
        self.read(self.put("personal/tasks.md", "# To do\n"))
        self.assertEqual(self.raw_docs(), [])

    def test_guides_shipped_at_the_root_are_not_documents(self):
        import auto_file
        cfg, root = self.cfg(), self.root
        for p in ("GUIDE.md", "GUIDA.md", "GUIDA-CLAUDE-CODE.md"):
            self.assertIsNone(auto_file.candidate(root, cfg, str(root / p), []), p)

    def test_continued_turn_must_end_with_the_whole_answer(self):
        import auto_file
        cfg, root = self.cfg(), self.root
        auto_file.save_state(root, cfg, "F1", {"kept": [{"raw": "raw/owner/a/a.md"}], "written": []})
        for out in (auto_file.check_turn(root, cfg, self.ev("I've noted that.", "F0"), [self.P()]),
                    auto_file.check_turn(root, cfg, self.ev(None, "F1"), [self.P()])):
            self.assertIn("complete answer to the owner's last message", out)
            self.assertIn("Do not mention this check", out)
            self.assertNotIn("do not repeat your answer", out)
            self.assertNotIn("end the turn", out)

    def test_document_read_after_a_page_is_asked_about_later(self):
        # handle() files things in order; check_turn must not make its rough flag permanent
        self.wrote(self.put("wiki/notes/a.md", "---\ntitle: A\nsources: [inference]\n---\nText.\n"))
        self.read(self.put("docs/b.md", "# B\nA rule.\n"))
        import auto_file
        cfg, root = self.cfg(), self.root
        states = list(auto_file.runtime_dir(root, cfg, auto_file.TAG).glob("*.json"))
        self.assertEqual(len(states), 1)
        key = states[0].stem
        self.assertFalse(auto_file.load_state(root, cfg, key)["kept"][0]["page"])
        ev = self.ev(None, key)
        auto_file.check_turn(root, cfg, ev, [self.P(), self.W("Write", "wiki/notes/a.md")])
        self.assertFalse(auto_file.load_state(root, cfg, key)["kept"][0]["page"])
        self.assertIsNotNone(auto_file.check_turn(root, cfg, ev, [self.P()]))


    # traced eval, 2026-12-22: the turn ends on "I'm now writing up the result", and no result follows
    def test_answer_only_announced_goes_on(self):
        import auto_file
        cfg, root = self.cfg(), self.root
        for msg in (
            "I've written `stock.csv` and saved the file. I'm now writing up the result for you.",
            "Tests for `slugify` are written, all 14 passed, and they're committed; I'm now writing up the summary.",
            "Writing up the result now: `truncate` is added to `text.py`, checked on sample inputs.",
            "I checked your to-do list for anything left open, and I'm writing up the answer now.",
            "The licence file is still missing. I\u2019m writing up where things stand now.",
            "I've written `USAGE.md` in the owner's language; I'm now wrapping up with a short report.",
            "It is committed; all that's left is to report the details.",
            "Ho corretto il file. Ora scrivo il riepilogo.",
            "Fatto, sto scrivendo la risposta.",
        ):
            with self.subTest(msg=msg):
                reason = auto_file.check_turn(root, cfg, self.ev(msg), [])
                self.assertIn("only announces", reason or "")
                self.assertIn("stands alone", reason)

    def test_real_answers_are_not_announcements(self):
        import auto_file
        cfg, root = self.cfg(), self.root
        for msg in (
            "Done: the total is 52.",
            "Are you writing up the results for the paper? I can help.",
            "Shall I start writing up the summary now?",
            "I'm not writing up the summary, as you asked.",
            "The guide says: \"I'm now writing up the summary\".",
            "The agent is writing the report now; I will tell you when it ends.",
            "Tip: before writing up the results, check the totals.",
            "I'm writing up the result now.\n\n" + "- The total is 52, and the crash is gone.\n" * 12,
            "",
        ):
            with self.subTest(msg=msg):
                self.assertIsNone(auto_file.check_turn(root, cfg, self.ev(msg), []))

    def test_announcement_through_the_hook_once(self):
        msg = "It works. I'm now writing up the summary."
        self.assertIn("only announces", str(self.stop(msg)))
        self.assertNotIn("only announces", str(self.stop(msg, active=True)))


def load_tests(loader, tests, pattern):  # only this class's own tests: the base ones run in their file
    names = sorted(n for n in SaveAtOnceRound2Tests.__dict__ if n.startswith("test_"))
    return unittest.TestSuite(SaveAtOnceRound2Tests(n) for n in names)


if __name__ == "__main__":
    unittest.main()
