"""Acceptance tests: Pangea requirement "save at once, keep what is read" (S1-S6).

Source: projects/brain-system/init-prompt-v0/proposals/pangea-save-at-once-requirement.md
Task: pangea-save-at-once. Written from the requirement alone, before the code.
Hooks are driven on the `Brain` fixture of test_hooks.py. Every hook exits 0.
Where the requirement leaves a detail open the test takes the most literal
reading and carries a `# ASSUMPTION:` comment.

Rubric (test | requirement sentence | breaks if). `existing` = guards behaviour that exists today.

| test | requirement | breaks if |
|---|---|---|
| test_s1_line_at_each_prompt | "one short line at each prompt" | save-check prints nothing at a prompt, only at the first, or a multi-line wall |
| test_s1_nothing_for_empty_prompt | "nothing for an empty prompt" | the S1 line is added to an empty or blank prompt |
| test_s1_rule_always_loaded_in_agents_md | "Always loaded (`AGENTS.md` § 10)" | § 10 of AGENTS.md has no save-in-the-same-turn rule |
| test_s2_defaults_user_said | "A hook fills the missing standard fields" (defaults, user-said) | a default is missing or wrong (confidence, sources, dates, status...) |
| test_s2_defaults_agent_written | defaults for a non user-said memory | confidence/sources default not switched by trust |
| test_s2_type_defaults_to_context | "`type: context`" | missing type left empty |
| test_s2_adds_index_line_and_log_entry | "adds the `MEMORY.md` line and the `memory/log.md` entry" | no line or no log entry written |
| test_s2_never_changes_written_fields | "It never changes a field the model wrote" | the hook overwrites a model field or the text |
| test_s2_no_duplicate_line_or_entry | "never adds a second line or entry for the same id" | a second Write/Edit event appends another line or log entry |
| test_s2_restricted_not_indexed | "never indexes a memory that is `restricted`" | restricted memory gets a MEMORY.md line |
| test_s2_unconfirmed_not_indexed | "never indexes a memory that is ... not `confirmed`" | candidate/draft memory gets a line |
| test_s2_edit_to_unconfirmed_drops_line | "A memory edited to a status other than `confirmed` loses its `MEMORY.md` line too" | the line stays after the status change |
| test_s2_section_placement | "the line goes under Preferences, Constraints or Decisions" | line appended at the end whatever the type |
| test_s2_supersedes_retires_old_user_said | "A new `confirmed` memory that names an existing one in `supersedes` retires it" | old file keeps status or line |
| test_s2_non_user_said_cannot_retire_user_said | "does not retire a `user-said` memory for one that is not `user-said`: leaves both and tells the model" | an agent memory retires a user-said one, or the model is not told |
| test_switch_off_disables_both_hooks | "With `enabled` false, neither hook does anything" | disabled config still files, indexes or blocks |
| test_hooks_fail_open_on_garbage | "Hooks fail open, silently ... Exit 0 always" | garbage stdin gives non-zero exit or output |
| test_s3_copies_each_document_type_byte_for_byte | "copies it byte for byte to `raw/owner/<name>/src-<yyyymmdd>-<name>.<ext>`" for the 8 extensions (existing) | a type missing, bytes altered, wrong path, or a readable `.docx` (compressed XML) refused |
| test_s3_unreadable_docx_not_copied_and_said | "Never copied, and said so to the model: ... a `.docx` whose text code cannot read" | a `.docx` that is not a zip, is truncated or has a corrupt `word/document.xml` stream is copied, gets a record, or is skipped silently; or every `.docx` is refused |
| test_s3_meta_record_fields | the record carries `id`, `title`, `origin`... `supersedes` | a field missing or wrong (sha256, origin, authority...) |
| test_s3_tells_model_path_and_wiki | "tells the model the path and that its useful points go to the wiki" | no additionalContext, or no path |
| test_s3_same_content_nothing_new | "Same content: nothing new" | a second read (same or other session) adds a copy |
| test_s3_changed_content_new_superseding_version | "Changed content: a new version that `supersedes` the old one; a raw file is never modified" | old version overwritten, or no supersedes |
| test_s3_not_a_document_layers_hidden_root | the brain's own layers, hidden folders, root instruction/readme files | such a file is copied |
| test_s3_not_a_document_other_types | "Document: `.md ... .htm`" | a .py/.png/.csv file is copied |
| test_s3_secret_not_copied_and_said | "Never copied, and said so to the model: a file with a secret" | secret file copied, or silent, or secret echoed |
| test_s3_git_ignored_not_copied_and_said | "one that Git ignores (`inbox/` included)" | ignored file copied or silent |
| test_s3_outside_brain_not_copied_and_said | "one outside the brain" | outside file copied or silent |
| test_s3_symlink_not_copied | "symlinks" | a symlink is followed and copied |
| test_s3_size_limit | "files over 10 MB" | a 10 MB+ file copied, or a 1 MB one refused |
| test_s3_empty_file_not_copied | "empty files" | empty file copied |
| test_s3_session_written_file_not_a_document | "files this session wrote" | a file the session Wrote is later archived as the owner's |
| test_s3_session_written_file_not_a_document_later_session | files a session created with Write ... "also in later sessions" | the memory of Writes is per session only |
| test_s3_schema_registry_folder_skipped | "a first-level folder listed in `.brain/schema.md` § Folder registry" | registry folder content copied |
| test_s3_config_skip_folder | "a folder in the config list `auto_file.skip`" | skip list ignored |
| test_s3_nested_git_repo_skipped | "a file inside a nested Git repository" | nested repo file copied |
| test_s3_same_name_different_origin | "Two documents with the same name and different origins get different `<name>` folders" | second doc overwrites or mixes into the first folder |
| test_s4_wiki_defaults_index_log | "The hook fills the missing minimum fields, adds the `wiki/index.md` line and the `wiki/log.md` entry" + S4 defaults | missing field, line or entry |
| test_s4_never_changes_written_fields_no_duplicates | "Same limits as S2" | wiki hook rewrites a field, or duplicates line/entry |
| test_s4_non_pages_ignored | "`README.md`, `index.md` and `log.md` are not pages" | such files get indexed or filled |
| test_s4_restricted_not_indexed | "Same limits as S2" (restricted) | restricted page gets an index line |
| test_s5_blocks_claim_without_write | "if the reply says something was noted, saved or will be remembered (English, Italian) and nothing durable was written ... the turn goes on once" | no block for a false "noted" |
| test_s5_write_in_durable_place_clears_noted | "a successful Write or Edit since the last prompt in `memory/`, `wiki/`, ..." | block although a durable write happened |
| test_s5_noted_needs_durable_place_saved_any_write | "For 'saved': any successful write" | "noted" accepts any write, or "saved" does not |
| test_s5_failed_write_does_not_count | "a successful Write or Edit" | a failed write clears the claim |
| test_s5_write_before_last_prompt_does_not_count | "since the owner's last message" | an older turn's write clears this turn's claim |
| test_s5_stop_hook_active_never_blocks | "Never twice in a row (`stop_hook_active`)" | blocks with the flag set |
| test_s5_never_in_cloud_session | "never in a cloud session" | blocks when CLAUDE_CODE_REMOTE=true |
| test_s5_negation_code_and_quotes_are_no_claim | "A negated claim ... is no claim, and text inside code blocks or quoted lines is not read" | negation, code or quote blocks |
| test_s5_no_claim_no_block | only a claim blocks | blocks on any reply |
| test_s5_document_kept_without_wiki_blocks_once_per_document | "The same for a document kept by S3 ... once per document" | no block, a second block for the same doc, or block after a wiki page |
| test_s6_one_prompt_session_is_substantive | "Every ended session with at least one prompt reaches the next session" | one-prompt session dropped (`substantive`) |
| test_s6_no_prompt_no_tool_not_substantive | existing: a session with nothing is not worth a claim | empty sessions claimed |
| test_s6_prompt_shown_whole_through_next_session | "A prompt is shown whole up to ... 2,000 characters"; "The text says the prompts are the owner's own words" | cut at 200, session dropped, no owner's-words text |
| test_s6_digest_under_limit_keeps_prompts_whole | prompt "shown whole" | digest cuts prompts at 200 |
| test_s6_digest_over_limit_shortens_longest_in_middle | "the longest prompts are shortened in the middle, with a mark" | tail cut, nothing shortened, short prompts hit |
| test_s6_over_limit_no_session_disappears | "no session disappears" | later sessions cut off by the global truncation |
"""
from __future__ import annotations

import datetime as dt
import hashlib
import io
import json
import os
import random
import re
import subprocess
import sys
import tempfile
import unittest
import zipfile
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent))
import test_hooks as th  # noqa: E402  (Brain fixture; also puts the hooks _lib on sys.path)
import observations  # noqa: E402


class AcceptanceSaveAtOnceTests(unittest.TestCase):
    TODAY = "2026-09-26"
    DOC_EXTS = [".md", ".markdown", ".txt", ".rst", ".pdf", ".docx", ".html", ".htm"]

    # ---------- fixture helpers ----------

    def setUp(self):
        p = mock.patch.dict(os.environ)
        p.start()
        self.addCleanup(p.stop)
        os.environ.pop("CLAUDE_CODE_REMOTE", None)
        self.b = th.Brain()
        self.addCleanup(self.b.cleanup)
        self.root = self.b.root
        subprocess.run(["git", "init", "-q"], cwd=self.root, check=True)
        (self.root / ".gitignore").write_text("inbox/\nignored/\n", encoding="utf-8")
        self.rng = random.Random(20261220)

    def cfg_set(self, enabled=True, skip=()):
        c = self.root / ".brain" / "config.md"
        t = c.read_text(encoding="utf-8")
        block = '"auto_file": %s,\n  "capture": {' % json.dumps({"enabled": enabled, "skip": list(skip)})
        self.assertIn('"capture": {', t)
        c.write_text(t.replace('"capture": {', block, 1), encoding="utf-8")

    def send(self, script, payload=None, raw=None):
        rc, out, err = self.b.hook(script, payload, raw=raw)
        self.assertEqual(rc, 0, f"{script} must exit 0: {err}")
        return out

    def evt(self, name, session="sess-A", **kw):
        d = {"session_id": session, "hook_event_name": name, "cwd": str(self.root)}
        d.update(kw)
        return d

    def tool_evt(self, tool, path, session="sess-A", name="PostToolUse"):
        d = self.evt(name, session, tool_name=tool, tool_input={"file_path": str(path)},
                     tool_response={"success": True})
        if name == "PostToolUseFailure":
            d["error"] = "simulated failure"
            d.pop("tool_response")
        return d

    def read(self, path, session="sess-A"):
        p = self.tool_evt("Read", path, session)
        self.send("capture.py", p)
        return self.send("auto-file.py", p)

    def wrote(self, path, session="sess-A", tool="Write"):
        p = self.tool_evt(tool, path, session)
        self.send("capture.py", p)
        return self.send("auto-file.py", p)

    def cap_tool(self, tool, rel, session="sess-A", failed=False):
        name = "PostToolUseFailure" if failed else "PostToolUse"
        self.send("capture.py", self.tool_evt(tool, self.root / rel, session, name))

    def prompt(self, text, session="sess-A"):
        p = self.evt("UserPromptSubmit", session, prompt=text)
        self.send("capture.py", p)
        return self.send("save-check.py", p)

    def stop(self, msg, session="sess-A", active=False):
        return self.send("save-check.py", self.evt("Stop", session, last_assistant_message=msg,
                                                   stop_hook_active=active))

    @staticmethod
    def ctx(out):
        return (out or {}).get("hookSpecificOutput", {}).get("additionalContext", "")

    @staticmethod
    def blocked(out):
        return bool(out) and out.get("decision") == "block" and bool(out.get("reason"))

    @staticmethod
    def docx_bytes(text):
        """A minimal real .docx: a deflated zip whose text is in word/document.xml."""
        parts = {
            "[Content_Types].xml":
                '<?xml version="1.0" encoding="UTF-8"?>'
                '<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">'
                '<Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>'
                '<Default Extension="xml" ContentType="application/xml"/>'
                '<Override PartName="/word/document.xml" ContentType="application/'
                'vnd.openxmlformats-officedocument.wordprocessingml.document.main+xml"/></Types>',
            "_rels/.rels":
                '<?xml version="1.0" encoding="UTF-8"?>'
                '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
                '<Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/'
                'relationships/officeDocument" Target="word/document.xml"/></Relationships>',
            "word/document.xml":
                '<?xml version="1.0" encoding="UTF-8"?>'
                '<w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main">'
                '<w:body><w:p><w:r><w:t>%s</w:t></w:r></w:p></w:body></w:document>' % text,
        }
        buf = io.BytesIO()
        with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
            for name, xml in parts.items():
                z.writestr(name, xml)
        return buf.getvalue()

    def put(self, rel, data=None):
        p = self.root / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        if data is None:
            data = f"Owner document {rel}\nSynthetic text.\n"
        p.write_bytes(data.encode("utf-8") if isinstance(data, str) else data)
        return p

    def text(self, rel):
        p = self.root / rel
        return p.read_text(encoding="utf-8") if p.is_file() else ""

    def fm(self, rel):
        return th.parse_frontmatter(self.text(rel))[0] or {}

    def lines_with(self, rel, needle):
        return [l for l in self.text(rel).splitlines() if needle in l]

    # ---- raw/owner helpers ----

    def raw_docs(self):
        base = self.root / "raw" / "owner"
        if not base.is_dir():
            return []
        return sorted(p for p in base.rglob("*") if p.is_file() and not p.name.endswith(".meta.md"))

    def raw_metas(self):
        base = self.root / "raw" / "owner"
        return sorted(base.rglob("*.meta.md")) if base.is_dir() else []

    def control(self, tag="c"):
        """A plain document that must be kept: proves the hook works in the same fixture."""
        before = len(self.raw_docs())
        self.read(self.put(f"docs/control-{tag}.md"))
        self.assertEqual(len(self.raw_docs()), before + 1, "control document was not kept")

    def assert_not_kept(self, path):
        before = self.raw_docs()
        out = self.read(path)
        self.assertEqual(self.raw_docs(), before, f"{path} must not be copied")
        return out

    # ---- memory / wiki helpers ----

    def mem(self, id_, lines=("type: preference", "trust: user-said", "scope: general"), body="Prefers tea.\n",
            session="sess-A", tool="Write"):
        p = self.put(f"memory/insights/{id_}.md", "---\n" + "\n".join(lines) + "\n---\n" + body)
        return self.wrote(p, session, tool)

    def wiki(self, rel, lines=("title: Page A",), body="Body text.\n"):
        p = self.put(rel, "---\n" + "\n".join(lines) + "\n---\n" + body)
        return self.wrote(p)

    def index_lines(self, id_):
        return self.lines_with("memory/MEMORY.md", f"insights/{id_}.md")

    def section_of(self, id_):
        cur = None
        for l in self.text("memory/MEMORY.md").splitlines():
            if l.startswith("## "):
                cur = l[3:].strip()
            elif f"insights/{id_}.md" in l:
                return cur
        return None

    def sha(self, data):
        return hashlib.sha256(data).hexdigest()

    # ================= S1 =================

    def test_s1_line_at_each_prompt(self):
        for n, text in enumerate(["Hello there", "We decided to use Postgres", "ok"]):
            out = self.prompt(text, "S1")
            c = self.ctx(out).strip()
            self.assertTrue(c, f"prompt {n}: no S1 line")
            self.assertNotIn("\n", c, "one line")
            # ASSUMPTION: "one short line" means a single line of at most 400 characters
            self.assertLessEqual(len(c), 400)

    def test_s1_nothing_for_empty_prompt(self):
        for text in ["", "   ", "\n\t "]:
            out = self.send("save-check.py", self.evt("UserPromptSubmit", prompt=text))
            self.assertFalse(self.ctx(out).strip(), repr(text))

    def test_s1_rule_always_loaded_in_agents_md(self):
        t = (th.SRC / "AGENTS.md").read_text(encoding="utf-8")
        m = re.search(r"^## 10\..*?(?=^## 11\.)", t, re.S | re.M)
        self.assertIsNotNone(m)
        # ASSUMPTION: the rule is worded with save/write near "same turn" or "at once"
        pat = (r"(?i)(save|write|written)[^.\n]{0,80}(same turn|at once)|"
               r"(same turn|at once)[^.\n]{0,80}(save|write|written)")
        self.assertRegex(m.group(0), pat)

    # ================= S2 =================

    def test_s2_defaults_user_said(self):
        self.mem("d-001")
        f = self.fm("memory/insights/d-001.md")
        due = str(dt.date.fromisoformat(self.TODAY) + dt.timedelta(days=90))
        want = {"id": "d-001", "type": "preference", "status": "confirmed", "scope": "general",
                "confidence": "high", "created_at": self.TODAY, "reviewed_at": self.TODAY,
                "review_due_at": due, "sensitivity": "internal", "trust": "user-said"}
        for k, v in want.items():
            self.assertEqual(str(f.get(k)), v, k)
        # ASSUMPTION: session id in the source entry is the session_id of the event
        self.assertIn(f"user-explicit:{self.TODAY}/sess-A", str(f.get("sources")))

    def test_s2_defaults_agent_written(self):
        self.mem("d-002", ("type: constraint", "trust: agent-written", "scope: general"))
        f = self.fm("memory/insights/d-002.md")
        self.assertEqual(str(f.get("confidence")), "medium")
        self.assertIn(f"session:{self.TODAY}/sess-A", str(f.get("sources")))
        self.assertNotIn("user-explicit", str(f.get("sources")))
        self.assertEqual(str(f.get("status")), "confirmed")

    def test_s2_type_defaults_to_context(self):
        self.mem("d-003", ("trust: user-said", "scope: general"))
        self.assertEqual(str(self.fm("memory/insights/d-003.md").get("type")), "context")

    def test_s2_adds_index_line_and_log_entry(self):
        self.mem("i-001")
        self.assertEqual(len(self.index_lines("i-001")), 1)
        # ASSUMPTION: a log entry is one line that names the id
        self.assertEqual(len(self.lines_with("memory/log.md", "i-001")), 1)
        self.assertIn("pref-001", self.text("memory/MEMORY.md"), "existing lines stay")

    def test_s2_never_changes_written_fields(self):
        lines = ("id: w-001", "type: decision-pointer", "trust: agent-written", "scope: project-x",
                 "status: confirmed", "confidence: low", "created_at: 2020-01-01", "reviewed_at: 2020-01-02",
                 "review_due_at: 2030-01-01", "sensitivity: private", "sources: [manual:seed]")
        body = "Unique body text 9f3a.\nSecond line.\n"
        self.mem("w-001", lines, body)
        t = self.text("memory/insights/w-001.md").splitlines()
        for l in lines:
            self.assertIn(l, t)
        self.assertIn("Unique body text 9f3a.", t)
        self.assertIn("Second line.", t)
        self.assertEqual(len(self.index_lines("w-001")), 1)

    def test_s2_no_duplicate_line_or_entry(self):
        self.mem("dup-1")
        self.mem("dup-1", tool="Edit")
        self.mem("dup-1", session="sess-B", tool="Edit")
        self.assertEqual(len(self.index_lines("dup-1")), 1)
        self.assertEqual(len(self.lines_with("memory/log.md", "dup-1")), 1)

    def test_s2_restricted_not_indexed(self):
        self.mem("r-001", ("type: preference", "trust: user-said", "scope: general", "sensitivity: restricted"))
        self.assertEqual(self.index_lines("r-001"), [])
        self.mem("ok-001")
        self.assertEqual(len(self.index_lines("ok-001")), 1)

    def test_s2_unconfirmed_not_indexed(self):
        for st in ("candidate", "draft", "emergent"):
            id_ = f"u-{st}"
            self.mem(id_, ("type: preference", "trust: agent-written", "scope: general", f"status: {st}"))
            self.assertEqual(self.index_lines(id_), [], st)
        self.mem("ok-002")
        self.assertEqual(len(self.index_lines("ok-002")), 1)

    def test_s2_edit_to_unconfirmed_drops_line(self):
        self.mem("e-001")
        self.assertEqual(len(self.index_lines("e-001")), 1)
        self.mem("e-001", ("type: preference", "trust: user-said", "scope: general", "status: candidate"),
                 tool="Edit")
        self.assertEqual(self.index_lines("e-001"), [])

    def test_s2_section_placement(self):
        self.put("memory/MEMORY.md", "# Memory index\n\n## Preferences\n\n- [pref-001](insights/pref-001.md): x\n\n"
                                      "## Constraints\n\n## Decisions\n\n")
        for id_, typ, want in (("s-pref", "preference", "Preferences"), ("s-con", "constraint", "Constraints"),
                               ("s-dec", "decision-pointer", "Decisions")):
            self.mem(id_, (f"type: {typ}", "trust: user-said", "scope: general"))
            # ASSUMPTION: section headings are exactly Preferences / Constraints / Decisions
            self.assertEqual(self.section_of(id_), want, id_)

    def test_s2_supersedes_retires_old_user_said(self):
        self.mem("m-old")
        self.assertEqual(len(self.index_lines("m-old")), 1)
        self.mem("m-new", ("type: preference", "trust: user-said", "scope: general", "supersedes: [m-old]"))
        old = self.fm("memory/insights/m-old.md")
        self.assertEqual(str(old.get("status")), "superseded")
        self.assertIn("m-new", str(old.get("superseded_by")))
        self.assertEqual(self.index_lines("m-old"), [])
        self.assertEqual(len(self.index_lines("m-new")), 1)

    def test_s2_non_user_said_cannot_retire_user_said(self):
        self.mem("n-old")
        before = self.text("memory/insights/n-old.md")
        out = self.mem("n-new", ("type: preference", "trust: agent-written", "scope: general",
                                 "supersedes: [n-old]"))
        self.assertEqual(self.text("memory/insights/n-old.md"), before)
        self.assertEqual(len(self.index_lines("n-old")), 1)
        self.assertTrue(self.ctx(out).strip(), "the model must be told")

    def test_switch_off_disables_both_hooks(self):
        self.cfg_set(enabled=False)
        before = self.text("memory/MEMORY.md")
        self.mem("off-1")
        self.assertEqual(self.text("memory/MEMORY.md"), before)
        self.assertNotIn("status", self.fm("memory/insights/off-1.md"))
        self.read(self.put("docs/off.md"))
        self.assertEqual(self.raw_docs(), [])
        self.prompt("We decided something", "OFF")
        self.cap_tool("Read", "docs/off.md", "OFF")
        self.assertFalse(self.blocked(self.stop("I have noted that.", "OFF")))
        self.assertFalse(self.ctx(self.prompt("another one", "OFF")).strip())

    def test_hooks_fail_open_on_garbage(self):
        for script in ("auto-file.py", "save-check.py"):
            for raw in ("", "not json", "[1,2]", "{}", '{"session_id": 5, "tool_input": 7}'):
                rc, out, _ = self.b.hook(script, None, raw=raw)
                self.assertEqual(rc, 0, f"{script} {raw!r}")
                self.assertIsNone(out, f"{script} {raw!r} must be silent")
        before = self.raw_docs()
        self.send("auto-file.py", self.evt("PostToolUse", tool_name="Read",
                                           tool_input={"file_path": str(self.root / "docs" / "missing.md")}))
        self.assertEqual(self.raw_docs(), before)

    # ================= S3 =================

    def test_s3_copies_each_document_type_byte_for_byte(self):
        for ext in self.DOC_EXTS:
            name = "paper" + ext.strip(".")
            if ext == ".pdf":
                data = bytes(self.rng.randrange(256) for _ in range(300))
            elif ext == ".docx":
                data = self.docx_bytes("Plain synthetic content for a docx")
            else:
                data = f"Plain synthetic content for {ext}\n".encode()
            p = self.put(f"docs/{name}{ext}", data)
            before = len(self.raw_docs())
            self.read(p)
            self.assertEqual(len(self.raw_docs()), before + 1, ext)
            copy = [c for c in self.raw_docs() if c.parent.name == name]
            self.assertEqual(len(copy), 1, ext)
            self.assertEqual(copy[0].read_bytes(), data, ext)
            self.assertEqual(copy[0].parent.parent, self.root / "raw" / "owner")
            self.assertRegex(copy[0].name, r"^src-\d{8}-%s%s$" % (re.escape(name), re.escape(ext)))
            # ASSUMPTION: <yyyymmdd> is the (test) date of the hook run
            self.assertIn("20260926", copy[0].name)

    def test_s3_meta_record_fields(self):
        data = b"Meta record source text.\n"
        self.read(self.put("docs/budget-plan.md", data))
        metas = self.raw_metas()
        self.assertEqual(len(metas), 1)
        f = th.parse_frontmatter(metas[0].read_text(encoding="utf-8"))[0]
        self.assertIsNotNone(f)
        for k in ("id", "title", "origin", "acquired_at", "retrieved_at", "supersedes"):
            self.assertIn(k, f, k)
        self.assertEqual(f["origin"], "docs/budget-plan.md")
        self.assertEqual(str(f["classification"]), "internal")
        self.assertEqual(f["sha256"], self.sha(data))
        self.assertEqual(str(f["pointer_only"]).lower(), "false")
        self.assertEqual(str(f["authority"]), "L1")
        self.assertEqual(str(f["status"]), "active")
        self.assertTrue(str(f["id"]).strip())
        self.assertTrue(str(f["title"]).strip())

    def test_s3_tells_model_path_and_wiki(self):
        out = self.read(self.put("docs/told.md"))
        c = self.ctx(out)
        copy = self.raw_docs()[0]
        self.assertIn(f"raw/owner/{copy.parent.name}/{copy.name}", c)
        self.assertIn("wiki", c.lower())

    def test_s3_same_content_nothing_new(self):
        p = self.put("docs/same.md")
        self.read(p)
        files = [(c, c.read_bytes()) for c in self.raw_docs() + self.raw_metas()]
        out = self.read(p)
        out2 = self.read(p, session="sess-Z")
        self.assertEqual([(c, c.read_bytes()) for c in self.raw_docs() + self.raw_metas()], files)
        self.assertEqual(len(self.raw_docs()), 1)
        for o in (out, out2):
            self.assertNotIn("raw/owner", self.ctx(o))

    def test_s3_changed_content_new_superseding_version(self):
        p = self.put("docs/evolving.md", "Version one text.\n")
        self.read(p)
        first = self.raw_docs()[0]
        first_bytes = first.read_bytes()
        first_meta = self.raw_metas()[0]
        first_meta_bytes = first_meta.read_bytes()
        id1 = str(th.parse_frontmatter(first_meta.read_text(encoding="utf-8"))[0]["id"])
        self.put("docs/evolving.md", "Version two text, changed.\n")
        self.read(p, session="sess-B")
        docs = self.raw_docs()
        self.assertEqual(len(docs), 2)
        self.assertEqual(first.read_bytes(), first_bytes, "a raw file is never modified")
        self.assertEqual(first_meta.read_bytes(), first_meta_bytes)
        new = [d for d in docs if d != first][0]
        self.assertEqual(new.read_bytes(), b"Version two text, changed.\n")
        newmeta = [m for m in self.raw_metas() if m != first_meta]
        self.assertEqual(len(newmeta), 1)
        f = th.parse_frontmatter(newmeta[0].read_text(encoding="utf-8"))[0]
        # ASSUMPTION: `supersedes` names the old record's `id`
        self.assertIn(id1, str(f["supersedes"]))

    def test_s3_not_a_document_layers_hidden_root(self):
        folders = ["memory", "wiki", "raw", "journal", "projects", "reports", "audits", ".brain", ".claude",
                   ".hidden", ".obsidian"]
        for fol in folders:
            self.assert_not_kept(self.put(f"{fol}/some-doc.md"))
        for rel in ("AGENTS.md", "CLAUDE.md", "README.md", "README.txt"):
            # ASSUMPTION: README.txt counts as a root readme file
            self.assert_not_kept(self.put(rel, "Root text.\n"))
        self.assert_not_kept(self.put("wiki/topic/deep/page.md"))
        self.control()

    def test_s3_not_a_document_other_types(self):
        for ext in (".py", ".json", ".csv", ".png", ".xlsx", ".zip", ".sh", ""):
            self.assert_not_kept(self.put(f"docs/thing{ext}", b"synthetic bytes 123\n"))
        self.control()

    def test_s3_secret_not_copied_and_said(self):
        secret = "ghp_" + "a1B2" * 9
        out = self.assert_not_kept(self.put("docs/with-secret.md", f"Notes\ntoken = {secret}\n"))
        self.assertTrue(self.ctx(out).strip(), "must be said to the model")
        self.assertNotIn(secret, json.dumps(out))
        self.control()

    def test_s3_git_ignored_not_copied_and_said(self):
        for rel in ("inbox/from-owner.md", "ignored/x.txt"):
            out = self.assert_not_kept(self.put(rel))
            self.assertTrue(self.ctx(out).strip(), rel)
        self.control()

    def test_s3_outside_brain_not_copied_and_said(self):
        outside = self.b.tmp / "outside.md"
        outside.write_text("Outside text.\n", encoding="utf-8")
        out = self.assert_not_kept(outside)
        self.assertTrue(self.ctx(out).strip())
        self.control()

    def test_s3_symlink_not_copied(self):
        real = self.put("docs/real-target.md")
        link = self.root / "docs" / "link.md"
        os.symlink(real, link)
        ext = self.b.tmp / "ext-target.md"
        ext.write_text("External target.\n", encoding="utf-8")
        link2 = self.root / "docs" / "link-out.md"
        os.symlink(ext, link2)
        self.assert_not_kept(link)
        self.assert_not_kept(link2)
        self.control()

    def test_s3_size_limit(self):
        # ASSUMPTION: 10 MB is 10 * 1024 * 1024 or 10 * 10**6; one byte over the larger one is over both
        big = self.put("docs/big.txt", b"a" * (10 * 1024 * 1024 + 1))
        self.assert_not_kept(big)
        mid = self.put("docs/one-mb.txt", b"b" * (1024 * 1024))
        before = len(self.raw_docs())
        self.read(mid)
        self.assertEqual(len(self.raw_docs()), before + 1)

    def test_s3_empty_file_not_copied(self):
        self.assert_not_kept(self.put("docs/empty.md", b""))
        self.control()

    def test_s3_unreadable_docx_not_copied_and_said(self):
        good = self.docx_bytes("Synthetic readable report. " * 20)
        with zipfile.ZipFile(io.BytesIO(good)) as z:
            info = z.getinfo("word/document.xml")
        # corrupt only the compressed text: the zip directory stays valid
        off = info.header_offset
        start = (off + 30 + int.from_bytes(good[off + 26:off + 28], "little")
                 + int.from_bytes(good[off + 28:off + 30], "little"))
        end = start + info.compress_size
        bad = {
            # not a zip: the header of an old binary or password-protected Word file, then noise
            "not-a-zip": bytes.fromhex("d0cf11e0a1b11ae1") + bytes(self.rng.randrange(256) for _ in range(300)),
            "truncated-zip": good[:len(good) // 2],
            "corrupt-text-stream": good[:start] + b"\xff" * info.compress_size + good[end:],
        }
        for name, data in bad.items():
            with self.subTest(name):
                # the fixture is unreadable by the stdlib too
                with self.assertRaises(Exception):
                    with zipfile.ZipFile(io.BytesIO(data)) as z:
                        z.read("word/document.xml")
                p = self.put(f"docs/{name}.docx", data)
                docs, metas = self.raw_docs(), self.raw_metas()
                out = self.read(p, session=f"sess-{name}")
                self.assertEqual(self.raw_docs(), docs, f"{name} must not be copied")
                self.assertEqual(self.raw_metas(), metas, f"{name} must get no record")
                self.assertTrue(self.ctx(out).strip(), f"{name}: must be said to the model")
        # positive control: a readable .docx at another path is kept
        before = len(self.raw_docs())
        self.read(self.put("docs/readable-report.docx", good))
        self.assertEqual(len(self.raw_docs()), before + 1, "a readable .docx was not kept")
        self.assertIn(good, [d.read_bytes() for d in self.raw_docs()])

    def test_s3_session_written_file_not_a_document(self):
        p = self.put("docs/made-by-model.md", "Written by the model.\n")
        self.wrote(p, "sess-A")
        self.assertEqual(self.raw_docs(), [])
        self.read(p, "sess-A")
        self.assertEqual(self.raw_docs(), [])
        self.control()

    def test_s3_session_written_file_not_a_document_later_session(self):
        p = self.put("docs/made-earlier.md", "Written by the model long ago.\n")
        self.wrote(p, "sess-A")
        self.send("capture.py", self.evt("SessionEnd", "sess-A", reason="other"))
        self.read(p, "sess-LATER")
        self.read(p, "sess-LATER2")
        self.assertEqual(self.raw_docs(), [])
        self.control()

    def test_s3_schema_registry_folder_skipped(self):
        self.put(".brain/schema.md",
                 "# Schema\n\n## Folder registry\n\n| Path | Zone | Holds | Status |\n|---|---|---|---|\n"
                 "| `notes-area/` | operational | living notes | created |\n\n## Folder rules\n")
        # ASSUMPTION: a registry row names the folder as `name/` in the first column
        self.assert_not_kept(self.put("notes-area/live.md"))
        self.control()

    def test_s3_config_skip_folder(self):
        self.cfg_set(enabled=True, skip=["scratch"])
        self.assert_not_kept(self.put("scratch/tmp.md"))
        self.control()

    def test_s3_nested_git_repo_skipped(self):
        sub = self.root / "other-repo"
        sub.mkdir()
        subprocess.run(["git", "init", "-q"], cwd=sub, check=True)
        self.assert_not_kept(self.put("other-repo/doc.md"))
        self.control()

    def test_s3_same_name_different_origin(self):
        a = self.put("alpha/notes.txt", "Alpha notes.\n")
        b = self.put("beta/notes.txt", "Beta notes, different.\n")
        self.read(a)
        self.read(b)
        docs = self.raw_docs()
        self.assertEqual(len(docs), 2)
        self.assertNotEqual(docs[0].parent, docs[1].parent)
        self.assertEqual({d.read_bytes() for d in docs}, {b"Alpha notes.\n", b"Beta notes, different.\n"})

    # ================= S4 =================

    def test_s4_wiki_defaults_index_log(self):
        self.wiki("wiki/notes/page-a.md", ("title: Page A",))
        f = self.fm("wiki/notes/page-a.md")
        due = str(dt.date.fromisoformat(self.TODAY) + dt.timedelta(days=90))
        want = {"id": "page-a", "title": "Page A", "type": "concept", "status": "emergent",
                "created_at": self.TODAY, "updated_at": self.TODAY, "review_due_at": due,
                "sensitivity": "internal"}
        for k, v in want.items():
            self.assertEqual(str(f.get(k)), v, k)
        self.assertIn("inference", str(f.get("sources")))
        self.assertEqual(len(self.lines_with("wiki/index.md", "page-a")), 1)
        self.assertEqual(len(self.lines_with("wiki/log.md", "page-a")), 1)

    def test_s4_never_changes_written_fields_no_duplicates(self):
        lines = ("id: page-b", "title: Page B", "type: entity", "status: draft", "sources: [raw/x/src.md]",
                 "created_at: 2020-01-01", "updated_at: 2020-01-02", "review_due_at: 2030-01-01",
                 "sensitivity: private")
        self.wiki("wiki/notes/page-b.md", lines, "Wiki body 77c.\n")
        t = self.text("wiki/notes/page-b.md").splitlines()
        for l in lines:
            self.assertIn(l, t)
        self.assertIn("Wiki body 77c.", t)
        self.wiki("wiki/notes/page-b.md", lines, "Wiki body 77c.\n")
        self.assertEqual(len(self.lines_with("wiki/index.md", "page-b")), 1)
        self.assertEqual(len(self.lines_with("wiki/log.md", "page-b")), 1)

    def test_s4_non_pages_ignored(self):
        for rel in ("wiki/notes/README.md", "wiki/notes/index.md", "wiki/notes/log.md"):
            p = self.put(rel, "Plain text, no frontmatter.\n")
            self.wrote(p)
            self.assertEqual(self.text(rel), "Plain text, no frontmatter.\n", rel)
        self.assertEqual(self.lines_with("wiki/index.md", "README"), [])
        self.assertEqual(self.lines_with("wiki/index.md", "notes/log"), [])
        self.wiki("wiki/notes/real.md")
        self.assertEqual(len(self.lines_with("wiki/index.md", "real")), 1)

    def test_s4_restricted_not_indexed(self):
        self.wiki("wiki/notes/secret-page.md", ("title: Secret page", "sensitivity: restricted"))
        self.assertEqual(self.lines_with("wiki/index.md", "secret-page"), [])
        self.wiki("wiki/notes/open-page.md", ("title: Open page",))
        self.assertEqual(len(self.lines_with("wiki/index.md", "open-page")), 1)

    # ================= S5 =================

    CLAIMS = ["I've noted that down.", "Noted, I will remember it.", "I have saved your preference.",
              "I saved it.", "I will remember that.", "Ho salvato la tua preferenza.",
              "Ho annotato la decisione.", "Lo ricorderò.", "Ho preso nota."]
    # ASSUMPTION: the Italian forms above are what "noted, saved or will be remembered" means in the owner's language

    def turn(self, msg, writes=(), session="S5", failed=(), active=False, prompt="Remember that I like tea."):
        self.prompt(prompt, session)
        for tool, rel in writes:
            self.cap_tool(tool, rel, session)
        for tool, rel in failed:
            self.cap_tool(tool, rel, session, failed=True)
        return self.stop(msg, session, active)

    def test_s5_blocks_claim_without_write(self):
        for i, msg in enumerate(self.CLAIMS):
            out = self.turn(msg, session=f"S5-{i}")
            self.assertTrue(self.blocked(out), msg)

    def test_s5_write_in_durable_place_clears_noted(self):
        places = ["memory/insights/x.md", "wiki/notes/x.md", "journal/2026/09/x.md", "projects/p/x.md",
                  ".brain/x.md", ".claude/x.md", "AGENTS.md"]
        for i, rel in enumerate(places):
            for tool in ("Write", "Edit"):
                out = self.turn("I've noted that down.", [(tool, rel)], session=f"D{i}{tool}")
                self.assertFalse(self.blocked(out), f"{tool} {rel}")

    def test_s5_noted_needs_durable_place_saved_any_write(self):
        out = self.turn("I've noted it.", [("Write", "docs/out.txt")], session="N1")
        self.assertTrue(self.blocked(out), "noted: a write outside the durable places does not count")
        out = self.turn("I saved it.", [("Write", "docs/out.txt")], session="N2")
        self.assertFalse(self.blocked(out), "saved: any successful write counts")
        out = self.turn("Ho salvato il file.", [("Edit", "docs/out.txt")], session="N3")
        self.assertFalse(self.blocked(out))

    def test_s5_failed_write_does_not_count(self):
        out = self.turn("I've noted it.", failed=[("Write", "memory/insights/x.md")], session="F1")
        self.assertTrue(self.blocked(out))
        out = self.turn("I saved it.", failed=[("Write", "docs/y.txt")], session="F2")
        self.assertTrue(self.blocked(out))

    def test_s5_write_before_last_prompt_does_not_count(self):
        self.prompt("first message", "O1")
        self.cap_tool("Write", "memory/insights/old.md", "O1")
        self.stop("Done, nothing to claim.", "O1")
        self.prompt("second message: remember that I like tea", "O1")
        self.assertTrue(self.blocked(self.stop("I've noted that.", "O1")))

    def test_s5_stop_hook_active_never_blocks(self):
        out = self.turn("I've noted that down.", active=True, session="A1")
        self.assertFalse(self.blocked(out))
        self.assertIsNone(out)

    def test_s5_never_in_cloud_session(self):
        self.prompt("Remember that I like tea.", "CL")
        with mock.patch.dict(os.environ, {"CLAUDE_CODE_REMOTE": "true"}):
            out = self.stop("I've noted that down.", "CL")
        self.assertIsNone(out)
        self.assertTrue(self.blocked(self.turn("I've noted that down.", session="CL2")),
                        "the same claim outside the cloud is blocked")

    def test_s5_negation_code_and_quotes_are_no_claim(self):
        msgs = ["I have not saved anything yet.", "Non ho salvato nulla.",
                "Here is the snippet:\n```\nI've noted it.\n```\nThat is all.",
                "You wrote:\n> I've noted it, I will remember that\nWhat do you mean?"]
        for i, msg in enumerate(msgs):
            self.assertFalse(self.blocked(self.turn(msg, session=f"NG{i}")), msg)
        self.assertTrue(self.blocked(self.turn("I've noted it.", session="NG-ctl")))

    def test_s5_no_claim_no_block(self):
        for i, msg in enumerate(["The answer is 42.", "Ecco il riepilogo richiesto.", "Done."]):
            self.assertFalse(self.blocked(self.turn(msg, session=f"NC{i}")), msg)

    def test_s5_document_kept_without_wiki_blocks_once_per_document(self):
        s = "DOC"
        d1 = self.put("docs/first.md")
        self.prompt("Read docs/first.md and summarise it", s)
        self.read(d1, s)
        self.assertEqual(len(self.raw_docs()), 1)
        self.assertTrue(self.blocked(self.stop("The plan has three phases.", s)))
        self.prompt("thanks", s)
        self.assertFalse(self.blocked(self.stop("You are welcome.", s)), "once per document")
        d2 = self.put("docs/second.md")
        self.prompt("Read docs/second.md too", s)
        self.read(d2, s)
        self.assertTrue(self.blocked(self.stop("It lists two risks.", s)), "a new document: again")
        d3 = self.put("docs/third.md")
        self.prompt("Read docs/third.md as well", s)
        self.read(d3, s)
        self.cap_tool("Write", "wiki/notes/third-summary.md", s)
        self.assertFalse(self.blocked(self.stop("It lists one risk.", s)), "a wiki page was written")

    # ================= S6 =================

    @staticmethod
    def prompt_entry(text):
        return {"at": "2026-09-26T08:00:00+02:00", "kind": "prompt", "text": text}

    def words(self, n, tag=""):
        s = tag
        while len(s) < n:
            s += f" w{self.rng.randrange(10 ** 6)}"
        return s[:n]

    def pending_file(self, d, stem, prompts):
        p = Path(d) / f"{stem}.jsonl"
        rows = [self.prompt_entry(t) for t in prompts]
        p.write_text("\n".join(json.dumps(r) for r in rows) + "\n", encoding="utf-8")
        return p

    def test_s6_one_prompt_session_is_substantive(self):
        # ASSUMPTION: cfg is the plain config dict; the shipped default min_prompts (2) must not apply
        for cfg in ({}, {"capture": {"min_prompts": 2}}):
            self.assertTrue(observations.substantive([self.prompt_entry("one prompt only")], cfg), cfg)
            self.assertTrue(observations.substantive(
                [self.prompt_entry("one prompt only"), {"kind": "end"}], cfg), cfg)

    def test_s6_no_prompt_no_tool_not_substantive(self):
        self.assertFalse(observations.substantive([{"kind": "end", "reason": "other"}], {}))
        self.assertFalse(observations.substantive([], {}))

    def test_s6_prompt_shown_whole_through_next_session(self):
        long = self.words(2000, "LONGPROMPT")
        self.send("capture.py", self.evt("UserPromptSubmit", "sess-old", prompt=long))
        self.send("capture.py", self.evt("SessionEnd", "sess-old", reason="other"))
        out = self.send("capture.py", self.evt("UserPromptSubmit", "sess-new", prompt="Hello again"))
        c = self.ctx(out)
        self.assertIn(long, c, "the whole 2,000 characters")
        # ASSUMPTION: the wording contains "own words"
        self.assertIn("own words", c.lower())

    def test_s6_digest_under_limit_keeps_prompts_whole(self):
        with tempfile.TemporaryDirectory() as d:
            a, b = self.words(2000, "AAA"), self.words(1500, "BBB")
            files = [self.pending_file(d, "s1", [a]), self.pending_file(d, "s2", [b, "short one"])]
            out = observations.digest(files, 6000)
        self.assertIn(a, out)
        self.assertIn(b, out)
        self.assertIn("short one", out)

    def test_s6_digest_over_limit_shortens_longest_in_middle(self):
        with tempfile.TemporaryDirectory() as d:
            long = self.words(2000, "LONGEST")
            short1 = self.words(80, "S1SHORT")
            short2 = self.words(90, "S2SHORT")
            files = [self.pending_file(d, "sessone", [long, short1]), self.pending_file(d, "sesstwo", [short2])]
            out = observations.digest(files, 1500)
        self.assertNotIn(long, out)
        self.assertIn(long[:100], out)
        self.assertIn(long[-100:], out)
        self.assertLess(out.index(long[:100]), out.index(long[-100:]))
        self.assertIn(short1, out)
        self.assertIn(short2, out)
        self.assertIn("sessone", out)
        self.assertIn("sesstwo", out)
        # ASSUMPTION: shortening the prompts is enough to bring the digest within its limit here
        self.assertLessEqual(len(out), 1500)

    def test_s6_over_limit_no_session_disappears(self):
        with tempfile.TemporaryDirectory() as d:
            files = [self.pending_file(d, f"sess{i:02d}", [self.words(600, f"P{i:02d}-")]) for i in range(12)]
            out = observations.digest(files, 2000)
        for i in range(12):
            self.assertIn(f"sess{i:02d}", out)
            self.assertIn(f"P{i:02d}-", out)


if __name__ == "__main__":
    unittest.main()
