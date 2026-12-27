"""Mutation-tester (2026-12-23): document reading, raw writes, shell paths, tool-call bookkeeping."""
from __future__ import annotations

import io
import json
import os
import subprocess
import sys
import time
import unittest
import zipfile
import zlib
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent))
from test_save_at_once_round2 import SaveAtOnceRound2Tests as R2  # noqa: E402

SECRET = "ghp_" + "a1B2" * 9


class BookkeepingTests(R2):
    def af(self):
        import auto_file
        return auto_file

    def docx(self, xml, name="word/document.xml"):
        buf = io.BytesIO()
        with zipfile.ZipFile(buf, "w") as z:
            z.writestr(name, xml)
        return buf.getvalue()

    def bash(self, command, session="sess-A", cwd=None, response="ok"):
        d = self.evt("PostToolUse", session, tool_name="Bash", tool_input={"command": command},
                     tool_response=response)
        if cwd:
            d["cwd"] = str(cwd)
        return self.af().handle(self.root, self.cfg(), d)

    def call(self, tool, path, session="sess-A", response="ok"):
        d = self.evt("PostToolUse", session, tool_name=tool, tool_input={"file_path": str(path)},
                     tool_response=response)
        return self.af().handle(self.root, self.cfg(), d)

    def state(self, session="sess-A"):
        return self.af().load_state(self.root, self.cfg(), session)

    # ---- read_plain ----
    def test_read_plain_refuses_links_specials_and_sizes(self):
        af = self.af()
        self.put("docs/ok.md", "text\n")
        self.assertEqual(af.read_plain(self.root, "docs/ok.md"), b"text\n")
        outside = self.b.tmp / "out"
        outside.mkdir()
        (outside / "o.md").write_text("outside\n", encoding="utf-8")
        os.symlink(outside, self.root / "linked")
        self.assertIsNone(af.read_plain(self.root, "linked/o.md"), "a linked folder is not followed")
        os.symlink(outside / "o.md", self.root / "docs/soft.md")
        self.assertIsNone(af.read_plain(self.root, "docs/soft.md"))
        os.link(outside / "o.md", self.root / "docs/hard.md")
        self.assertIsNone(af.read_plain(self.root, "docs/hard.md"), "a hard link may be a file from outside")
        os.mkfifo(self.root / "docs/pipe.md")
        self.assertIsNone(af.read_plain(self.root, "docs/pipe.md"))
        self.put("docs/empty.md", b"")
        self.assertIsNone(af.read_plain(self.root, "docs/empty.md"))
        self.put("docs/one.md", b"x")
        self.assertEqual(af.read_plain(self.root, "docs/one.md"), b"x")
        with mock.patch.object(af, "DOC_MAX", 8):
            self.put("docs/at.md", b"12345678")
            self.put("docs/over.md", b"123456789")
            self.assertEqual(af.read_plain(self.root, "docs/at.md"), b"12345678")
            self.assertIsNone(af.read_plain(self.root, "docs/over.md"))
        self.assertEqual(af.DOC_MAX, 10485760)

    # ---- document_text and refusal ----
    def test_secret_in_utf16_or_split_docx_or_plain_pdf_stream_refused(self):
        af = self.af()
        said = "it holds what looks like a secret"
        for enc in ("utf-16-le", "utf-16-be"):
            bom = b"\xff\xfe" if enc.endswith("le") else b"\xfe\xff"
            data = bom + f"token {SECRET}\n".encode(enc)
            self.assertEqual(af.refusal(self.root, "docs/a.txt", data, ""), said, enc)
        split = "<w:p><w:r><w:t>%s</w:t></w:r><w:r><w:t>%s</w:t></w:r></w:p>" % (SECRET[:10], SECRET[10:])
        self.assertEqual(af.refusal(self.root, "docs/a.docx", self.docx(split), ""), said)
        self.assertEqual(af.refusal(self.root, "docs/a.docx",
                                    self.docx('<r Target="%s"/>' % SECRET, "word/_rels/a.rels"), ""), said)
        pdf = b"%PDF-1.4\nstream\n(" + SECRET.encode() + b")\nendstream\n%%EOF\n"
        self.assertEqual(af.refusal(self.root, "docs/a.pdf", pdf, ""), said)
        self.assertEqual(af.refusal(self.root, "docs/a.md", b"Plain.\n", "shown " + SECRET), said)

    def test_a_docx_code_cannot_open_is_refused_not_copied_unchecked(self):
        af = self.af()
        said = "code cannot read its text to look for a secret"
        big = self.docx("<a>12345</a>")
        with mock.patch.object(af, "patient_patterns", None):  # a brain without the patient check
            self.assertEqual(af.refusal(self.root, "docs/a.docx", b"PK not a real archive", ""), said)
            with mock.patch.object(af, "UNZIP_MAX", 11):
                self.assertEqual(af.refusal(self.root, "docs/a.docx", big, ""), said)
            self.assertIsNone(af.refusal(self.root, "docs/a.docx", big, ""))
            self.assertIsNone(af.refusal(self.root, "docs/a.pdf", b"%PDF-1.4\n%%EOF\n", ""),
                              "a PDF without streams was scanned as it is")
            self.call("Read", self.put("docs/broken.docx", b"PK not a real archive"))
        self.assertEqual(self.raw_docs(), [])

    def test_document_text_shapes(self):
        af = self.af()
        two = "<w:p><w:t>al</w:t></w:p><w:p><w:t>pha</w:t></w:p>"
        self.assertTrue(af.document_text(self.docx(two), ".docx").endswith("\nal\npha\n"))
        data = self.docx("<a>12345</a>")
        with mock.patch.object(af, "UNZIP_MAX", 12):
            self.assertIn("12345", af.document_text(data, ".docx"))
        with mock.patch.object(af, "UNZIP_MAX", 11):
            self.assertIsNone(af.document_text(data, ".docx"))
        self.assertIsNone(af.document_text(b"%PDF-1.4\n%%EOF\n", ".pdf"))
        pdf = b"stream\nAAAA\nendstream\nstream\r\nBBBB\r\nendstream\n"
        self.assertEqual(af.document_text(pdf, ".pdf"), "AAAA\nBBBB")
        with mock.patch.object(af, "UNZIP_MAX", 4):
            self.assertEqual(af.document_text(pdf, ".pdf"), "AAAA")
        self.assertEqual(af.UNZIP_MAX, 31457280)

    def test_ignored_by_git_answers(self):
        af = self.af()
        self.assertIs(af.ignored_by_git(self.root, "ignored/a.md"), True)
        self.assertIs(af.ignored_by_git(self.root, "docs/a.md"), False)
        broken = subprocess.CompletedProcess([], 128)
        with mock.patch.object(af.subprocess, "run", return_value=broken):
            self.assertIsNone(af.ignored_by_git(self.root, "docs/a.md"))
            self.assertIs(af.ignored_by_git(self.b.tmp / "nogit", "a.md"), False)
        with mock.patch.object(af.subprocess, "run", side_effect=OSError("no git")):
            self.assertIsNone(af.ignored_by_git(self.root, "docs/a.md"))
            self.assertIs(af.ignored_by_git(self.b.tmp / "nogit", "a.md"), False)

    # ---- _write_new ----
    def test_write_new_never_replaces_and_leaves_no_temp(self):
        af = self.af()
        target = self.root / "raw/owner/w/x.md"
        self.assertIs(af._write_new(target, b"one"), True)
        self.assertIs(af._write_new(target, b"two"), False)
        self.assertEqual(target.read_bytes(), b"one")
        self.assertEqual([p.name for p in target.parent.iterdir()], ["x.md"])
        self.assertEqual(target.stat().st_mode & 0o777, 0o644)

    def test_new_version_supersedes_the_latest_one(self):
        af, cfg = self.af(), self.cfg()
        ids = []
        for text in ("v1\n", "v2\n", "v3\n"):
            self.put("docs/plan.md", text)
            raw, note = af.keep_document(self.root, cfg, "docs/plan.md")
            fm = self.fm(raw[:-3] + ".meta.md")
            ids.append((fm["id"], fm["supersedes"], note))
        self.assertIn(ids[0][1], (None, "null"))
        self.assertEqual(ids[1][1], ids[0][0])
        self.assertEqual(ids[2][1], ids[1][0])
        self.assertIn("(new)", ids[0][2])
        self.assertIn(f"(a new version of {ids[1][0]}; correct the pages that cite the old one)", ids[2][2])

    # ---- shell_paths ----
    def test_shell_paths_reads_and_writes(self):
        sp = self.af().shell_paths
        self.assertEqual(sp("cat a.md"), (["a.md"], []))
        self.assertEqual(sp("/bin/cat -n a.md b.md"), (["a.md", "b.md"], []))
        self.assertEqual(sp("cat < a.md"), (["a.md"], []))
        self.assertEqual(sp("cat a.md > b.md"), (["a.md"], ["b.md"]))
        self.assertEqual(sp("echo x >> b.md"), ([], ["b.md"]))
        self.assertEqual(sp("echo x | tee -a c.md d.md"), ([], ["c.md", "d.md"]))
        self.assertEqual(sp("cd docs && cat a.md; head b.md || tail c.md"), (["a.md", "b.md", "c.md"], []))
        reads, writes = sp("cat <<EOF > e.md\ncat secret.md\nEOF")  # a heredoc's body is not a command
        self.assertNotIn("secret.md", reads)
        self.assertEqual(writes, ["e.md"])
        self.assertEqual(sp("cat a.md\ncat b.md"), (["a.md", "b.md"], []))
        self.assertEqual(sp("cat 'x\ncat ok.md"), (["ok.md"], []))
        self.assertEqual(sp("echo >"), ([], []))
        self.assertEqual(sp("grep x a.md"), ([], []))

    # ---- handle ----
    def test_bash_read_keeps_the_document_relative_to_cwd(self):
        self.put("docs/a.md", "Alpha.\n")
        out = self.bash("cat a.md", cwd=self.root / "docs")
        self.assertTrue(out.startswith("[brain auto-file] "), out)
        self.assertEqual(len(self.raw_docs()), 1)
        self.assertEqual(len(self.state()["kept"]), 1)
        kept = self.state()["kept"][0]
        self.assertEqual((kept["page"], kept["asked"]), (False, False))

    def test_secret_shown_by_a_tool_blocks_the_copy_and_is_said_once(self):
        p = self.put("docs/a.md", "Plain.\n")
        out = self.call("Read", p, response={"text": SECRET})
        self.assertIn("looks like a secret", out)
        self.assertNotIn(SECRET, out)
        self.assertEqual(self.raw_docs(), [])
        self.assertIsNone(self.call("Read", p, response={"text": SECRET}))
        self.assertIn("docs/a.md", self.state()["refused"])

    def test_file_the_session_wrote_by_shell_or_write_is_never_the_owners(self):
        af = self.af()
        self.put("docs/made.md", "model text\n")
        self.put("docs/other.md", "model text 2\n")
        self.bash("echo x > docs/made.md")
        self.call("Write", self.root / "docs/other.md")
        self.assertIsNone(self.bash("cat docs/made.md docs/other.md", session="sess-later"))
        self.assertEqual(self.raw_docs(), [])
        self.assertEqual(self.state()["written"], ["docs/made.md", "docs/other.md"])
        self.call("Write", self.root / "docs/other.md")
        self.assertEqual(self.state()["written"], ["docs/made.md", "docs/other.md"])
        self.assertEqual(af._authored_path(self.root).read_text(encoding="utf-8").splitlines(),
                         ["docs/made.md", "docs/other.md"])

    def test_edit_of_an_owner_document_does_not_make_it_the_models(self):
        for n, tool in enumerate(("Edit", "MultiEdit")):
            p = self.put(f"docs/own{n}.md", f"owner text {n}\n")
            self.call(tool, p)
            self.assertNotIn(f"docs/own{n}.md", self.af().authored(self.root, self.cfg()))
            self.call("Read", p, session="sess-later")
        self.assertEqual(len(self.raw_docs()), 2)

    def test_cloud_session_writes_no_runtime_state(self):
        af = self.af()
        p = self.put("docs/c.md", "x\n")
        with mock.patch.dict(os.environ, {"CLAUDE_CODE_REMOTE": "true"}):
            self.call("Write", p)
            af.save_state(self.root, self.cfg(), "cl", {"kept": [], "written": ["a"]})
        self.assertFalse(af._authored_path(self.root).exists())
        self.assertFalse((self.root / ".brain/runtime.nosync/auto-file/cl.json").exists())

    def test_outside_and_linked_documents(self):
        outside = self.b.tmp / "outside.md"
        outside.write_text("x\n", encoding="utf-8")
        self.assertIn("outside.md is outside the brain and was not copied to raw/", self.call("Read", outside))
        self.assertIsNone(self.call("Read", outside))
        self.assertEqual(self.state()["refused"], [str(outside)])
        link = self.b.tmp / "link.md"
        os.symlink(outside, link)
        self.assertIsNone(self.call("Read", link))
        self.assertIsNone(self.call("Read", self.b.tmp / "absent.md"))
        self.assertEqual(self.raw_docs(), [])

    def test_bash_outside_path_after_a_brain_one_does_not_stop_the_rest(self):
        outside = self.b.tmp / "outside.md"
        outside.write_text("x\n", encoding="utf-8")
        self.put("docs/in.md", "inside\n")
        self.bash(f"cat {outside} docs/in.md")
        self.assertEqual(len(self.raw_docs()), 1)
        self.bash(f"echo a > {self.b.tmp}/w.md; echo b > docs/w.md")
        self.assertEqual(self.state()["written"], ["docs/w.md"])

    # ---- state ----
    def test_state_load_filters_junk_and_is_private(self):
        af, cfg = self.af(), self.cfg()
        self.assertEqual(af.session_key({"session_id": "../a b/C_1-"}), "abC_1-")
        self.assertEqual(af.session_key({}), "unknown")
        self.assertEqual(len(af.session_key({"session_id": "a" * 80})), 64)
        af.save_state(self.root, cfg, "s", {"kept": [{"raw": "r"}, {"raw": 1}, 3], "written": ["a", 2],
                                             "refused": ["z", None]})
        self.assertEqual(af.load_state(self.root, cfg, "s"),
                         {"kept": [{"raw": "r"}], "written": ["a"], "refused": ["z"]})
        f = af._state_path(self.root, cfg, "s")
        self.assertEqual(f.stat().st_mode & 0o777, 0o600)
        for junk in ("[1]", "not json", '{"kept": 1, "written": "x", "refused": 2}'):
            f.write_text(junk, encoding="utf-8")
            st = af.load_state(self.root, cfg, "s")
            self.assertEqual((st["kept"], st["written"]), ([], []), junk)

    def test_lock_is_released_waited_for_and_given_up(self):
        af, cfg = self.af(), self.cfg()
        import lock
        base = af.runtime_dir(self.root, cfg, "locks")
        with af.one_writer(self.root, cfg):
            with self.assertRaises(lock.LockHeld):
                lock.acquire(base, af.TAG, "other", 1, pid_bound=True)
        lock.acquire(base, af.TAG, "other", 1)
        t = time.monotonic()
        ran = []
        with af.one_writer(self.root, cfg, wait_s=0.3):
            ran.append(1)
        self.assertEqual(ran, [1])
        self.assertGreaterEqual(time.monotonic() - t, 0.3)
        with self.assertRaises(lock.LockHeld):
            lock.acquire(base, af.TAG, "third", 1)

    def test_the_lock_of_a_dead_hook_does_not_hold_the_next_one(self):
        af, cfg = self.af(), self.cfg()
        import lock
        with af.one_writer(self.root, cfg):
            held = lock.status(af.runtime_dir(self.root, cfg, "locks"))
        self.assertEqual([h.get("pid_bound") for h in held], [True])

    def test_prune_keeps_states_younger_than_thirty_days(self):
        af, cfg = self.af(), self.cfg()
        d = af.runtime_dir(self.root, cfg, af.TAG)
        d.mkdir(parents=True, exist_ok=True)
        for name, days in (("young", 29.9), ("old", 30.1)):
            f = d / f"{name}.json"
            f.write_text("{}", encoding="utf-8")
            past = time.time() - days * 86400
            os.utime(f, (past, past))
        af.prune_states(self.root, cfg)
        self.assertEqual(sorted(p.name for p in d.glob("*.json")), ["young.json"])

    def test_utf8_text_and_pdf_bound_across_compressed_streams(self):
        af = self.af()
        self.assertEqual(af.document_text("h\u00e9\n".encode("utf-8"), ".md"), "h\u00e9\n")
        pdf = b"".join(b"stream\n" + zlib.compress(t) + b"\nendstream\n" for t in (b"AAAA", b"BBBB"))
        with mock.patch.object(af, "UNZIP_MAX", 6):
            self.assertEqual(af.document_text(pdf, ".pdf"), "AAAA\nBB")

    def test_shell_paths_quoted_punctuated_and_single_tee(self):
        sp = self.af().shell_paths
        self.assertEqual(sp("cat 'my notes.md'"), (["my notes.md"], []))
        self.assertEqual(sp("cat docs/a,b@c.md"), (["docs/a,b@c.md"], []))
        self.assertEqual(sp("tee c.md"), ([], ["c.md"]))

    def test_non_string_or_empty_path_is_ignored(self):
        for bad in (5, "", None):
            d = self.evt("PostToolUse", tool_name="Write", tool_input={"file_path": bad})
            self.assertIsNone(self.af().handle(self.root, self.cfg(), d), repr(bad))
        self.assertEqual(self.state()["written"], [])

    def test_page_written_after_a_document_settles_it(self):
        self.call("Read", self.put("docs/a.md", "Alpha.\n"))
        self.assertIs(self.state()["kept"][0]["page"], False)
        self.call("Write", self.put("wiki/notes/a.md", "---\ntitle: A\n---\nText.\n"))
        self.assertIs(self.state()["kept"][0]["page"], True)
        self.assertIsNone(self.af().check_turn(self.root, self.cfg(), self.ev(None, "sess-A"), [self.P()]))

    def test_non_ascii_text_shown_reaches_the_patient_check_unescaped(self):
        af = self.af()
        stub = SimpleNamespace(redact=lambda t: t.replace("Niccol\u00f2", "[X]"))
        p = self.put("docs/a.md", "Plain.\n")
        with mock.patch.object(af, "patient_patterns", stub):
            out = self.call("Read", p, response={"text": "Niccol\u00f2"})
        self.assertIn("patient identifier", out)
        self.assertEqual(self.raw_docs(), [])

    def test_turn_writes_tool_entries(self):
        af = self.af()
        mem, other = self.W("Write", "memory/a.md"), self.W("Write", "docs/a.md")
        self.assertEqual(af.turn_writes([self.P(), other]), (False, True))
        self.assertEqual(af.turn_writes([self.P(), mem, other]), (True, True))
        self.assertEqual(af.turn_writes([mem, self.P()]), (False, False))

    def test_settings_shapes(self):
        s = self.af().settings
        self.assertEqual(s({}), {"enabled": True, "skip": []})
        self.assertEqual(s({"auto_file": {"enabled": False, "skip": ["/a/", "b"]}}),
                         {"enabled": False, "skip": ["a", "b"]})
        self.assertEqual(s({"auto_file": {"skip": "a"}}), {"enabled": True, "skip": []})

    # ---- end of turn ----
    def test_turn_writes_shell(self):
        af = self.af()
        def run(command, failed=False):
            return af.turn_writes([self.P(), {"kind": "tool", "tool": "Bash", "command": command, "failed": failed}])
        self.assertEqual(run("ls 2>/dev/null"), (False, False))
        self.assertEqual(run("ls > /dev/null 2>&1"), (False, False))
        self.assertEqual(run("echo x > out.txt"), (False, True))
        self.assertEqual(run("echo x > memory/a.md"), (True, True))
        self.assertEqual(run("echo x >> CLAUDE.md"), (True, True))
        self.assertEqual(run("cat memory/a.md"), (False, False))
        self.assertEqual(run("echo x > memory/a.md", failed=True), (False, False))
        self.assertIsNone(af.turn_writes([]))
        self.assertEqual(af.turn_writes([self.P()]), (False, False))
        self.assertIs(af.is_durable(".brain/runtime.nosync/x"), False)
        self.assertIs(af.is_durable(".brain/x.md"), True)


def load_tests(loader, tests, pattern):
    names = sorted(n for n in BookkeepingTests.__dict__ if n.startswith("test_"))
    return unittest.TestSuite(BookkeepingTests(n) for n in names)
