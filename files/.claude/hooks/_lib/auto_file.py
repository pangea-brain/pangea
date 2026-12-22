"""Bookkeeping of what a session saves and reads, done by code (Pangea 0.3.75, migration 0088).

Saving had a rule and no short path: a memory took six steps and four files, a document eleven,
so sessions said "noted" and wrote nothing. Here the model writes one file and this module does
the rest:
- a memory (`memory/insights/<id>.md`): missing standard fields, the MEMORY.md line, the log entry;
- a wiki page (`wiki/<topic>/<id>.md`): missing minimum fields, the index line, the log entry;
- a document of the owner's that a session reads: a byte-for-byte copy in `raw/owner/` with its record.

Used by `auto-file.py` (PostToolUse) and `save-check.py` (Stop). It never changes a field the
model wrote and never changes an existing raw file. The hooks run outside the Bash sandbox, so
every path is confined to the brain and a file is opened without following links.
"""
from __future__ import annotations

import contextlib
import datetime as dt
import hashlib
import io
import json
import os
import re
import shlex
import stat
import subprocess
import sys
import tempfile
import time
import unicodedata
import zipfile
import zlib
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from brain_common import (BrainError, atomic_write, append_line, confine, is_cloud, iso, now_local,
                          parse_frontmatter, rel_inside, runtime_dir, runtime_path, set_frontmatter_fields)
from secret_patterns import scan_secrets

try:  # company profile: a document with a patient identifier is never copied
    import patient_patterns
except ImportError:
    patient_patterns = None

TAG = "auto-file"
REVIEW_DAYS = 90
DOC_EXT = {".md", ".markdown", ".txt", ".rst", ".pdf", ".docx", ".html", ".htm"}
DOC_MAX = 10 * 1024 * 1024
UNZIP_MAX = 30 * 1024 * 1024
# `personal/` holds the personal profile's living, private notes (to-do list, applications): never a copy in raw/
OWN_LAYERS = {"memory", "wiki", "raw", "journal", "projects", "reports", "audits", "personal"}
ROOT_FILES = {"readme", "agents", "claude", "gemini", "license", "contributing", "changelog", "index",
              "kernel", "stability", "security", "review", "restore", "guide", "guida", "guida-claude-code"}
# A continued turn's last message is the one kept as the answer, the only one a headless run returns
LAST_MESSAGE = (" Then end with one message that stands alone: the complete answer to the owner's last message, "
                "corrected where needed, as short as it can be. Do not mention this check.")
MEMORY_TYPES = {"preference", "pattern", "constraint", "decision-pointer", "context", "risk", "learning"}
SECTIONS = {"preference": "Preferences", "constraint": "Constraints", "decision-pointer": "Decisions"}
TRUSTS = {"user-said", "agent-written", "external"}
STATUSES = {"confirmed", "superseded", "expired"}
NOT_PAGES = {"readme.md", "index.md", "log.md"}
WRITE_TOOLS = {"Write", "Edit", "MultiEdit"}
READERS = {"cat", "head", "tail", "sed", "less", "more", "pdftotext", "pandoc", "textutil", "nl", "bat"}
REGISTRY_FOLDER = re.compile(r"^\|\s*`([^`/<\s]+)/[^`]*`\s*\|")
REGISTRY_DOMAIN = re.compile(r"^\|\s*`wiki/([a-z0-9-]+)/[^`]*`\s*\|")
SUMMARY_MAX = 160


def settings(cfg: Dict[str, Any]) -> Dict[str, Any]:
    c = cfg.get("auto_file")
    c = c if isinstance(c, dict) else {}
    skip = c.get("skip")
    return {"enabled": c.get("enabled", True) is not False,
            "skip": [str(s).strip("/") for s in skip] if isinstance(skip, list) else []}


# --------------------------------------------------------------------------
# Session state and lock
# --------------------------------------------------------------------------

def session_key(event: Dict[str, Any]) -> str:
    return re.sub(r"[^A-Za-z0-9_-]", "", str(event.get("session_id") or ""))[:64] or "unknown"


def _state_path(root: Path, cfg: Dict[str, Any], key: str) -> Path:
    return runtime_dir(root, cfg, TAG) / f"{key}.json"


def load_state(root: Path, cfg: Dict[str, Any], key: str) -> Dict[str, Any]:
    """{"kept": [{"raw", "page", "asked"}], "written": [paths]} of one session; empty when unreadable."""
    empty: Dict[str, Any] = {"kept": [], "written": []}
    if is_cloud():  # nothing under the runtime folder in a cloud session (cloud mode R2.4)
        return empty
    try:
        data = json.loads(_state_path(root, cfg, key).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return empty
    if not isinstance(data, dict):
        return empty
    kept, written, refused = data.get("kept"), data.get("written"), data.get("refused")
    return {"kept": [k for k in kept if isinstance(k, dict) and isinstance(k.get("raw"), str)]
            if isinstance(kept, list) else [],
            "written": [w for w in written if isinstance(w, str)] if isinstance(written, list) else [],
            "refused": [r for r in refused if isinstance(r, str)] if isinstance(refused, list) else []}


def save_state(root: Path, cfg: Dict[str, Any], key: str, state: Dict[str, Any]) -> None:
    if not is_cloud():
        atomic_write(_state_path(root, cfg, key), json.dumps(state, ensure_ascii=False) + "\n", mode=0o600)


def _authored_path(root: Path) -> Path:
    return runtime_path(root, TAG, "written-by-sessions.txt")


def authored(root: Path, cfg: Dict[str, Any]) -> set:
    """Files that sessions created with Write: the model's own text, never the owner's document."""
    try:
        return set(_authored_path(root).read_text(encoding="utf-8").splitlines())
    except OSError:
        return set()


@contextlib.contextmanager
def one_writer(root: Path, cfg: Dict[str, Any], wait_s: float = 4.0):
    """Tool calls sent together run their hooks together: one at a time changes an index or the state.
    After the wait the work goes on without the lock: a late line is better than a lost memory."""
    if is_cloud():
        yield
        return
    import lock
    base = runtime_dir(root, cfg, "locks")
    owner, end, got = f"{TAG}-{os.getpid()}", time.monotonic() + wait_s, False
    while not got:
        try:
            lock.acquire(base, TAG, owner, 1, pid_bound=True)
            got = True
        except lock.LockHeld:
            if time.monotonic() > end:
                break
            time.sleep(0.05)
    try:
        yield
    finally:
        if got:
            lock.release(base, TAG, owner)


# --------------------------------------------------------------------------
# Small text helpers
# --------------------------------------------------------------------------

def quote(value: str) -> str:
    """A one-line YAML scalar that parse_frontmatter and a real YAML parser read back the same."""
    value = " ".join(value.split())
    if re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9 ._/()+-]*", value) and not re.fullmatch(r"[\d.]+", value) \
            and value.lower() not in ("null", "true", "false", "yes", "no", "on", "off"):
        return value
    return "'" + value.replace("'", "''") + "'"


def slug(text: str) -> str:
    text = unicodedata.normalize("NFKD", text).encode("ascii", "ignore").decode("ascii").lower()
    return re.sub(r"[^a-z0-9]+", "-", text).strip("-")[:60].strip("-") or "document"


def shorten(text: str, limit: int = SUMMARY_MAX) -> str:
    text = re.sub(r"\[([^\]]*)\]\([^)]*\)", r"\1", " ".join(text.split()))
    text = text.replace("[", "(").replace("]", ")").replace("**", "").replace("`", "")
    if len(text) <= limit:
        return text
    return text[:limit].rsplit(" ", 1)[0].rstrip(" ,;:") + "…"


def summary_of(fm: Dict[str, Any], body: str, keys: Tuple[str, ...]) -> str:
    for k in keys:
        if isinstance(fm.get(k), str) and fm[k].strip():
            return shorten(fm[k])
    for line in body.splitlines():
        line = line.strip()
        if line and not line.startswith(("#", "<!--", "```", "---", "|")):
            return shorten(re.sub(r"^([-*>]|\d+\.)\s+", "", line))
    return ""


def heading_first(body: str) -> str:
    """The body with its first `# ` heading moved up as a plain line: a memory's title sums it up better
    than the first, often wrapped, body line."""
    m = re.search(r"^#\s+(\S.*)$", body, re.M)
    return f"{m.group(1)}\n{body}" if m else body


def missing(fm: Dict[str, Any], defaults: Dict[str, Any]) -> Dict[str, Any]:
    """The defaults whose field the model left out or left empty."""
    return {k: v for k, v in defaults.items() if fm.get(k) in (None, "", [])}


def read_text(root: Path, rel: str) -> Optional[str]:
    try:
        p = confine(root, rel)
        if p.is_symlink() or not p.is_file():
            return None
        return p.read_text(encoding="utf-8")
    except (OSError, BrainError, UnicodeDecodeError):
        return None


def append_entry(path: Path, entry: str) -> None:
    """Append a log entry after exactly one blank line."""
    text = path.read_text(encoding="utf-8") if path.is_file() else ""
    lead = "" if not text or text.endswith("\n\n") else "\n" if text.endswith("\n") else "\n\n"
    append_line(path, lead + entry, mode=0o644)


def last_entry(log: str, ident: str) -> Optional[str]:
    """The last log entry about this id, or None."""
    found = None
    for block in re.split(r"(?m)^(?=## \[)", log):
        head = re.match(r"## \[[^\]]*\] [a-z-]+ \| (.*)", block)
        if head and ident in re.split(r"[\s,]+", head.group(1)):
            found = block
    return found


def last_list_line(lines: List[str], start: int, end: int) -> int:
    """Where a new list line goes in lines[start:end]: after the last one, or after the text."""
    last = None
    for i in range(start, end):
        if lines[i].startswith("- "):
            last = i + 1
        elif last == i and re.match(r"\s+\S", lines[i]):  # a wrapped line of the entry above
            last = i + 1
    if last is not None:
        return last
    while end > start and not lines[end - 1].strip():
        end -= 1
    return end


def add_line(text: str, line: str, start: int = 0, end: Optional[int] = None) -> str:
    lines = text.rstrip("\n").split("\n")
    end = len(lines) if end is None else min(end, len(lines))
    at = last_list_line(lines, start, end)
    new = [line]
    if at and lines[at - 1].strip() and not lines[at - 1].startswith(("- ", " ", "\t")):
        new.insert(0, "")
    if at < len(lines) and lines[at].strip() and not lines[at].startswith("- "):
        new.append("")
    return "\n".join(lines[:at] + new + lines[at:]) + "\n"


def section(text: str, heading: str) -> Optional[Tuple[int, int]]:
    """(first line after the `## ` or `### ` heading, end) of a section, or None."""
    lines = text.rstrip("\n").split("\n")
    level = len(heading) - len(heading.lstrip("#"))
    for i, line in enumerate(lines):
        if line.strip().lower() == heading.lower():
            for j in range(i + 1, len(lines)):
                m = re.match(r"(#+) ", lines[j])
                if m and len(m.group(1)) <= level:
                    return i + 1, j
            return i + 1, len(lines)
    return None


# --------------------------------------------------------------------------
# A memory: one write
# --------------------------------------------------------------------------

def memory_id(cfg: Dict[str, Any], rel: str) -> Optional[str]:
    parts = Path(rel).parts
    if len(parts) == 3 and parts[0] == cfg["paths"]["memory"] and parts[1] == "insights" \
            and parts[2].endswith(".md"):
        return parts[2][:-3]
    return None


def drop_index_line(index: str, ident: str) -> str:
    target = f"](insights/{ident}.md)"
    out, skip = [], False
    for line in index.split("\n"):
        if line.startswith("- ") and target in line:
            skip = True
            continue
        if skip and re.match(r"\s+\S", line):  # the wrapped rest of that entry
            continue
        skip = False
        out.append(line)
    return "\n".join(out)


def _retire(root: Path, cfg: Dict[str, Any], new_id: str, fm: Dict[str, Any], now: dt.datetime,
            sid: str) -> List[str]:
    """Close the memories that a new confirmed one names in `supersedes`."""
    mem, notes = cfg["paths"]["memory"], []
    olds = fm.get("supersedes")
    for old in olds if isinstance(olds, list) else [olds]:
        if not isinstance(old, str) or not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._-]*", old) or old == new_id:
            continue
        rel = f"{mem}/insights/{old}.md"
        text = read_text(root, rel)
        if text is None:
            notes.append(f"`supersedes: {old}`: no such memory, check the id")
            continue
        try:
            ofm, _ = parse_frontmatter(text)
        except BrainError:
            ofm = None
        if not ofm or ofm.get("status") != "confirmed":
            continue
        if ofm.get("trust") == "user-said" and fm.get("trust") != "user-said":
            notes.append(f"{rel} holds the owner's own words and was not retired: only their newer words "
                         "(trust: user-said) replace it")
            continue
        path = confine(root, rel)
        atomic_write(path, set_frontmatter_fields(text, {"status": "superseded", "superseded_by": new_id}))
        _unlist(root, cfg, old)
        append_entry(root / mem / "log.md",
                     f"## [{now.date().isoformat()}] supersede | {old}\n- actor: auto-file hook, session {sid}\n"
                     f"- reason: replaced by {new_id}")
        notes.append(f"{old} retired")
    return notes


def _unlist(root: Path, cfg: Dict[str, Any], ident: str) -> bool:
    index = confine(root, f"{cfg['paths']['memory']}/MEMORY.md")
    text = index.read_text(encoding="utf-8") if index.is_file() else ""
    new = drop_index_line(text, ident)
    if new == text:
        return False
    atomic_write(index, new)
    return True


def _apply_caps(root: Path, cfg: Dict[str, Any], day: str) -> List[str]:
    """Bring MEMORY.md sections back to `memory_context.section_caps` (brain-memory write step 5):
    the plan of memory_caps.py, applied. The insight files stay; only index lines move."""
    script = root / ".claude" / "skills" / "brain-memory" / "scripts"
    if not (script / "memory_caps.py").is_file():
        return []
    sys.path.insert(0, str(script))
    try:
        import memory_caps
        plan = memory_caps.plan(root)
    except Exception:  # noqa: BLE001 - no caps configured or a broken setup: memory_lint reports it
        return []
    finally:
        with contextlib.suppress(ValueError):
            sys.path.remove(str(script))
    if not plan.get("moves"):
        return []
    mem = cfg["paths"]["memory"]
    index = confine(root, f"{mem}/MEMORY.md")
    text = index.read_text(encoding="utf-8")
    for m in plan["moves"]:
        text = drop_index_line(text, m["id"])
        if m.get("insight_ok") and m.get("add_index_line"):
            ins = read_text(root, m["insight"])
            if ins is not None:
                atomic_write(confine(root, m["insight"]),
                             set_frontmatter_fields(ins, {"index_line": quote(m["add_index_line"])}))
    atomic_write(index, text)
    if plan.get("log_line"):
        append_entry(root / mem / "log.md", plan["log_line"].replace("{today}", day))
    return [f"section cap: {', '.join(m['id'] for m in plan['moves'])} left the index (files kept)"]


def file_memory(root: Path, cfg: Dict[str, Any], rel: str, sid: str) -> Optional[str]:
    """Complete one memory file; the text for the model, or None when there is nothing to say."""
    ident, mem = memory_id(cfg, rel), cfg["paths"]["memory"]
    text = read_text(root, rel)
    if ident is None or text is None:
        return None
    try:
        fm, body = parse_frontmatter(text)
    except BrainError as exc:
        return f"{rel}: frontmatter not readable ({exc}). Fix it: the memory is not listed yet."
    if not fm:
        return f"{rel}: no frontmatter. Add type, trust and scope: the memory is not listed yet."
    now = now_local(cfg)
    day = now.date().isoformat()
    said = fm.get("trust") == "user-said"
    fill = missing(fm, {
        "id": quote(ident), "type": "context", "status": "confirmed", "scope": "general",
        "confidence": "high" if said else "medium",
        "sources": f"[{'user-explicit' if said else 'session'}:{day}/{sid[:8]}]",
        "created_at": day, "reviewed_at": day,
        "review_due_at": (now.date() + dt.timedelta(days=REVIEW_DAYS)).isoformat(), "sensitivity": "internal"})
    if fill:
        atomic_write(confine(root, rel), set_frontmatter_fields(text, fill))
        fm = {**fm, **{k: v for k, v in fill.items() if k != "id"}}
        fm.setdefault("id", ident)
    notes = [f"filled in: {', '.join(fill)}"] if fill else []
    if fm.get("type") not in MEMORY_TYPES:
        notes.append(f"`type: {fm.get('type')}` is not a memory type: use one of {', '.join(sorted(MEMORY_TYPES))}")
    if fm.get("id") not in (ident, None) and str(fm["id"]) != ident:
        notes.append(f"`id: {fm['id']}` differs from the file name {ident}: make them the same")

    index = confine(root, f"{mem}/MEMORY.md")
    log_path = confine(root, f"{mem}/log.md")
    listed = index.read_text(encoding="utf-8") if index.is_file() else "# Memory index\n"
    entry = last_entry(log_path.read_text(encoding="utf-8") if log_path.is_file() else "", ident)
    has_sections = re.search(r"(?m)^## ", listed) is not None
    why_not = ("status " + str(fm.get("status")) if fm.get("status") != "confirmed"
               else "restricted" if fm.get("sensitivity") == "restricted"
               else "no trust" if fm.get("trust") not in TRUSTS
               else f"no MEMORY.md section for type {fm.get('type')}"
               if has_sections and fm.get("type") not in SECTIONS else None)
    if fm.get("status") not in STATUSES:
        notes.append(f"`status: {fm.get('status')}` is not valid: a memory is written `confirmed` "
                     "(memory_lint allows confirmed, superseded, expired)")
    if fm.get("trust") not in TRUSTS:
        notes.append("`trust` is missing or wrong: set user-said (the owner's own words), agent-written or "
                     "external; it is listed once it has one")
    if why_not:
        if _unlist(root, cfg, ident):
            notes.append(f"taken out of MEMORY.md ({why_not})")
    # A line that a person or memory_caps.py took out stays out: only a memory never listed gets one.
    elif f"](insights/{ident}.md)" not in listed and not fm.get("index_line") \
            and (entry is None or "- not listed:" in entry):
        line = (f"- [{ident}](insights/{ident}.md) — {fm.get('type')} · {fm.get('trust')} — "
                f"{summary_of(fm, heading_first(body), ('description', 'title')) or ident} — {fm.get('review_due_at')}")
        where = section(listed, "## " + SECTIONS[fm["type"]]) if fm.get("type") in SECTIONS else None
        atomic_write(index, add_line(listed, line, *(where or (0, None))))
        notes.append("listed in MEMORY.md")
        notes += _apply_caps(root, cfg, day)
        if entry is not None:
            append_entry(log_path, f"## [{day}] review | {ident}\n- actor: auto-file hook, session {sid[:8]}\n"
                                   "- reason: now confirmed and listed")
    if entry is None:
        append_entry(log_path, f"## [{day}] write | {ident}\n- actor: model, session {sid[:8]} (auto-file hook)\n"
                               f"- trust: {fm.get('trust')}"
                     + (f"\n- not listed: {why_not}" if why_not else ""))
        notes.append("logged")
    if fm.get("status") == "confirmed" and fm.get("supersedes"):
        notes += _retire(root, cfg, ident, fm, now, sid[:8])
    if not notes:
        return None
    fix = fm.get("trust") not in TRUSTS or fm.get("status") not in STATUSES or fm.get("type") not in MEMORY_TYPES
    return f"{rel}: {'; '.join(notes)}. {'Fix what is named above' if fix else 'Nothing else to do for this memory'}" \
           + (" (read the file again before editing it)." if fill else ".")


# --------------------------------------------------------------------------
# A wiki page: one write
# --------------------------------------------------------------------------

def registry(root: Path) -> Tuple[set, set]:
    """(first-level folders, wiki domains) of .brain/schema.md § Folder registry; empty before scope."""
    folders, domains = set(), set()
    for line in (read_text(root, ".brain/schema.md") or "").splitlines():
        m = REGISTRY_FOLDER.match(line)
        if m:
            folders.add(m.group(1))
        m = REGISTRY_DOMAIN.match(line)
        if m:
            domains.add(m.group(1))
    return folders, domains


def is_page(cfg: Dict[str, Any], rel: str) -> bool:
    parts = Path(rel).parts
    return (len(parts) >= 2 and parts[0] == cfg["paths"]["wiki"] and parts[-1].endswith(".md")
            and parts[-1].lower() not in NOT_PAGES)


def _evidence(root: Path, sources: Any) -> str:
    """The highest authority among the cited raw records (schema § Scope fields); L0 without any."""
    levels = []
    for s in sources if isinstance(sources, list) else [sources]:
        if not isinstance(s, str) or not s.startswith("raw/"):
            continue
        meta = s if s.endswith(".meta.md") else s.rsplit(".", 1)[0] + ".meta.md"
        try:
            fm, _ = parse_frontmatter(read_text(root, meta) or "")
        except BrainError:
            fm = None
        if fm and fm.get("authority") in ("L1", "L2", "L3", "L4"):
            levels.append(fm["authority"])
    return min(levels) if levels else "L0"


def _index_page(index: str, rel_in_wiki: str, line: str) -> str:
    parts = Path(rel_in_wiki).parts
    if len(parts) == 1:
        first = re.search(r"(?m)^## ", index)
        end = index[:first.start()].count("\n") if first else None
        return add_line(index, line, 0, end)
    domain, topic = parts[0], parts[1] if len(parts) > 2 else None
    lines = index.rstrip("\n").split("\n")
    where = None
    for i, text in enumerate(lines):  # a section names its folder in a `Category: [<domain>/]` line
        if text.startswith("Category:") and f"]({domain}/" in text:
            end = next((j for j in range(i, len(lines)) if lines[j].startswith("## ")), len(lines))
            where = (i + 1, end)
            break
    where = where or section(index, f"## {domain}") or section(index, f"## {domain.replace('-', ' ')}")
    if where is None:
        return index.rstrip("\n") + f"\n\n## {domain}\n\n{line}\n"
    start, end = where
    if topic:
        for i in range(start, end):
            if lines[i].strip() in (f"### {topic}/", f"### {topic}"):
                stop = next((j for j in range(i + 1, end) if lines[j].startswith("### ")), end)
                return add_line(index, line, i + 1, stop)
    else:
        end = next((i for i in range(start, end) if lines[i].startswith("### ")), end)
    return add_line(index, line, start, end)


def file_page(root: Path, cfg: Dict[str, Any], rel: str, sid: str) -> Optional[str]:
    """Complete one wiki page; the text for the model, or None."""
    text = read_text(root, rel)
    if text is None or not is_page(cfg, rel):
        return None
    wiki, ident = cfg["paths"]["wiki"], Path(rel).name[:-3]
    try:
        fm, body = parse_frontmatter(text)
    except BrainError as exc:
        return f"{rel}: frontmatter not readable ({exc}). Fix it: the page is not in the index yet."
    bare = fm is None
    if bare:
        fm, body = {}, text
        text = "---\n---\n" + text
    now = now_local(cfg)
    day = now.date().isoformat()
    h1 = re.search(r"(?m)^# (.+)$", body)
    title = fm.get("title") if isinstance(fm.get("title"), str) and fm["title"].strip() else \
        (h1.group(1).strip() if h1 else ident.replace("-", " "))
    defaults = {"id": quote(ident), "title": quote(title), "type": "concept", "status": "emergent",
                "sources": "[inference]", "created_at": day, "updated_at": day,
                "review_due_at": (now.date() + dt.timedelta(days=REVIEW_DAYS)).isoformat(),
                "sensitivity": "internal"}
    parts = Path(rel).parts
    domains = registry(root)[1]
    if len(parts) > 2 and parts[1] in domains:
        defaults["domain"] = f"[{parts[1]}]"
        defaults["evidence_level"] = _evidence(root, fm.get("sources"))
    fill = missing(fm, defaults)
    if fill:
        if bare:
            text = "---\n" + "\n".join(f"{k}: {v}" for k, v in fill.items()) + "\n---\n" + body
        else:
            text = set_frontmatter_fields(text, fill)
        atomic_write(confine(root, rel), text)
        fm, _ = parse_frontmatter(text)
    notes = [f"filled in: {', '.join(fill)}"] if fill else []
    if "domain" in defaults and fm.get("evidence_level") and "evidence_level" not in fill:
        srcs = fm.get("sources") if isinstance(fm.get("sources"), list) else [fm.get("sources")]
        cited = any(isinstance(s, str) and s.startswith("raw/") for s in srcs)
        due = _evidence(root, srcs)
        if not (cited and due == "L0") and str(fm.get("evidence_level")) != due:  # as wiki_lint judges it
            notes.append(f"`evidence_level: {fm.get('evidence_level')}` but its sources give {due}: set it to {due}")
    if fm.get("sources") == ["inference"] and "sources" in fill:
        notes.append("no source was named, so it counts as inference: if it comes from a document or from the "
                     "owner, set `sources`")
    page_id = str(fm.get("id"))
    index_path, log_path = confine(root, f"{wiki}/index.md"), confine(root, f"{wiki}/log.md")
    index = index_path.read_text(encoding="utf-8") if index_path.is_file() else "# Wiki index\n"
    inside = Path(rel).relative_to(wiki).as_posix()
    entry = last_entry(log_path.read_text(encoding="utf-8") if log_path.is_file() else "", page_id)
    why_not = ("status " + str(fm.get("status")) if fm.get("status") in ("deprecated", "archived")
               else "restricted" if fm.get("sensitivity") == "restricted" else None)
    if not why_not and f"]({inside})" not in index and f"](<{inside}>)" not in index:
        n = len(fm["sources"]) if isinstance(fm.get("sources"), list) else 1
        link = f"<{inside}>" if " " in inside else inside
        body_summary = summary_of(fm, body, ("description", "summary"))
        line = (f"- [{shorten(title)}]({link}) — {body_summary + ' — ' if body_summary else ''}"
                f"{fm.get('status')} — {n} source{'' if n == 1 else 's'}")
        atomic_write(index_path, _index_page(index, inside, line))
        notes.append("listed in wiki/index.md")
    if entry is None:
        srcs = fm.get("sources") if isinstance(fm.get("sources"), list) else [fm.get("sources")]
        append_entry(log_path, f"## [{day}] write | {page_id}\n- by: model, session {sid[:8]} (auto-file hook)\n"
                               f"- sources: {', '.join(str(s) for s in srcs)}")
        notes.append("logged")
    if domains and len(parts) > 2:
        if parts[1] not in domains:
            notes.append(f"wiki/{parts[1]}/ is not in .brain/schema.md § Folder registry: move the page to a "
                         "registered domain, or add the row")
        folder = Path(rel).parent
        if not (root / folder / "README.md").is_file():
            notes.append(f"{folder.as_posix()}/ has no README.md (type: category): write it")
    if not notes:
        return None
    return f"{rel}: {'; '.join(notes)}" + (" (read the file again before editing it)." if fill else ".")


# --------------------------------------------------------------------------
# A document of the owner's that a session reads
# --------------------------------------------------------------------------

def candidate(root: Path, cfg: Dict[str, Any], path: Any, written: List[str]) -> Optional[str]:
    """The brain-relative path of a file that is a document, or None (silent)."""
    if not isinstance(path, str) or not path or Path(path).suffix.lower() not in DOC_EXT:
        return None
    rel = rel_inside(root, path)
    if rel is None or rel in written or rel in authored(root, cfg):
        return None
    parts = Path(rel).parts
    if any(p.startswith(".") for p in parts):
        return None
    if len(parts) == 1:
        return None if Path(rel).stem.lower() in ROOT_FILES else rel
    own = OWN_LAYERS | {cfg["paths"][k].split("/")[0] for k in ("memory", "wiki", "raw", "journal")}
    if parts[0] in own or parts[0] in registry(root)[0]:
        return None
    if any(rel == s or rel.startswith(s + "/") for s in settings(cfg)["skip"] if s):
        return None
    folder = root
    for part in parts[:-1]:
        folder = folder / part
        if (folder / ".git").exists():  # a nested repository is a project, not a document
            return None
    return rel


def read_plain(root: Path, rel: str) -> Optional[bytes]:
    """The bytes of a regular file under root, opening each folder without following a link. None: a
    link, a hard link, a special file, empty, or over DOC_MAX."""
    parts = Path(rel).parts
    fd = os.open(root, os.O_RDONLY | os.O_DIRECTORY)
    try:
        for part in parts[:-1]:
            nxt = os.open(part, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=fd)
            os.close(fd)
            fd = nxt
        ffd = os.open(parts[-1], os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=fd)
    except OSError:
        return None
    finally:
        os.close(fd)
    with os.fdopen(ffd, "rb") as f:
        st = os.fstat(f.fileno())
        if not stat.S_ISREG(st.st_mode) or st.st_nlink > 1 or not 0 < st.st_size <= DOC_MAX:
            return None
        data = f.read(DOC_MAX + 1)
    return data if 0 < len(data) <= DOC_MAX else None


def document_text(data: bytes, ext: str) -> Optional[str]:
    """The text to scan; None when code cannot read it (a PDF's text is compressed)."""
    if ext == ".docx":
        try:
            with zipfile.ZipFile(io.BytesIO(data)) as z:
                names = [i for i in z.infolist() if i.filename.endswith((".xml", ".rels"))]
                if sum(i.file_size for i in names) > UNZIP_MAX:
                    return None
                xml = "\n".join(z.read(i).decode("utf-8", "replace") for i in names)
        except (zipfile.BadZipFile, OSError, RuntimeError, NotImplementedError, ValueError):
            return None
        # Word splits a word over several runs: scan the joined text too
        return xml + "\n" + re.sub(r"<[^>]+>", "", re.sub(r"</w:p>", "\n", xml))
    if ext == ".pdf":
        # Page text sits in compressed streams: open the Flate ones, within the same bound as .docx.
        parts, total = [], 0
        for m in re.finditer(rb"stream\r?\n(.*?)\r?\nendstream", data, re.S):
            try:
                d = zlib.decompressobj().decompress(m.group(1), UNZIP_MAX - total)
            except zlib.error:
                d = m.group(1)
            total += len(d)
            parts.append(d.decode("latin-1"))
            if total >= UNZIP_MAX:
                break
        return "\n".join(parts) if parts else None
    if data[:2] in (b"\xff\xfe", b"\xfe\xff"):
        return data.decode("utf-16", "replace")
    return data.decode("utf-8", "replace")


def ignored_by_git(root: Path, rel: str) -> Optional[bool]:
    """True or False; None when Git is there and cannot say."""
    try:
        p = subprocess.run(["git", "-C", str(root), "check-ignore", "-q", "--", rel],
                           capture_output=True, timeout=5)
    except (OSError, subprocess.SubprocessError):
        return None if (root / ".git").exists() else False
    if p.returncode in (0, 1):
        return p.returncode == 0
    return None if (root / ".git").exists() else False


def refusal(root: Path, rel: str, data: bytes, shown: str) -> Optional[str]:
    """Why a document must not enter raw/, or None."""
    if Path(rel).parts[0] == "inbox":
        return "Git ignores inbox/"
    ignored = ignored_by_git(root, rel)
    if ignored:
        return "Git ignores it"
    if ignored is None:
        return "Git could not say whether it is ignored"
    ext = Path(rel).suffix.lower()
    text = document_text(data, ext)
    if scan_secrets(data.decode("latin-1")) or scan_secrets(text or "") or scan_secrets(shown):
        return "it holds what looks like a secret"
    if patient_patterns is not None:
        if text is None or ext == ".pdf":  # PDF stream text is not reliable enough to clear a patient
            return "it may hold patient identifiers and code cannot read its text"
        if any(patient_patterns.redact(t) != t for t in (text, shown)):
            return "it holds what looks like a patient identifier"
    return None


def _records(base: Path) -> List[Tuple[Path, Dict[str, Any]]]:
    out = []
    for meta in sorted(base.glob("*/*.meta.md")):
        try:
            fm, _ = parse_frontmatter(meta.read_text(encoding="utf-8"))
        except (OSError, BrainError, UnicodeDecodeError):
            continue
        if fm:
            out.append((meta, fm))
    return out


def _write_new(path: Path, data: bytes) -> bool:
    """Create the file with these bytes; False when it exists. Never replaces anything."""
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(prefix=".tmp-", dir=str(path.parent))
    try:
        with os.fdopen(fd, "wb") as f:
            f.write(data)
            f.flush()
            os.fsync(f.fileno())
        os.chmod(tmp, 0o644)
        try:
            os.link(tmp, path)
        except FileExistsError:
            return False
        return True
    finally:
        os.unlink(tmp)


def keep_document(root: Path, cfg: Dict[str, Any], rel: str, shown: str = "") -> Tuple[Optional[str], Optional[str]]:
    """(raw path of a new copy or None, text for the model or None)."""
    data = read_plain(root, rel)
    if data is None:
        return None, None
    base = confine(root, f"{cfg['paths']['raw']}/owner")
    digest = hashlib.sha256(data).hexdigest()
    records = _records(base)
    if any(fm.get("sha256") == digest for _, fm in records):
        return None, None
    why = refusal(root, rel, data, shown)
    if why:
        return None, (f"{rel} was not copied to raw/: {why}. Decide by the data classes (AGENTS.md § 7): "
                      "a pointer, or only the points that may be kept.")
    mine = [(m, fm) for m, fm in records if fm.get("origin") == rel]
    closed = {fm.get("supersedes") for _, fm in mine}
    previous = next((fm for _, fm in reversed(mine) if fm.get("id") not in closed), None)
    name = slug(Path(rel).stem)
    if mine:
        series = mine[-1][0].parent.name
    else:
        series, n = name, 1
        while (base / series).exists():  # the same name, another document
            n += 1
            series = f"{name}-{n}"
    now = now_local(cfg)
    ext = Path(rel).suffix.lower()
    stem, n = f"src-{now.strftime('%Y%m%d')}-{series}", 1
    folder = confine(root, base / series)
    ids = {fm.get("id") for _, fm in records}
    while f"{stem}{'' if n == 1 else f'-{n}'}" in ids or any(folder.glob(f"{stem}{'' if n == 1 else f'-{n}'}.*")):
        n += 1
    ident = stem if n == 1 else f"{stem}-{n}"
    copy = folder / f"{ident}{ext}"
    if not _write_new(copy, data):
        return None, None
    fields = [("id", ident), ("title", quote(Path(rel).stem)), ("origin", quote(rel)), ("acquired_at", now.date()),
              ("retrieved_at", iso(now)), ("classification", "internal"), ("sha256", digest),
              ("pointer_only", "false"), ("license_or_rights", "the owner's own document"), ("authority", "L1"),
              ("status", "active")]
    fields.append(("supersedes", previous["id"] if previous else "null"))
    meta = "---\n" + "\n".join(f"{k}: {v}" for k, v in fields) + "\n---\n"
    try:
        done = atomic_write(folder / f"{ident}.meta.md", meta, exclusive=True)
    except OSError:
        done = False
    if not done:  # a copy without its record is a lint error
        copy.unlink()
        return None, None
    raw_rel = copy.relative_to(root).as_posix()
    what = f"a new version of {previous['id']}; correct the pages that cite the old one" if previous else "new"
    return raw_rel, (
        f"{rel} is kept in {raw_rel} ({what}). In this same turn file its useful points in the wiki: one Write "
        f"per subject, wiki/<topic>/<page>.md, frontmatter `title` and `sources: [{raw_rel}]`, then the text with "
        "the exact names, numbers, dates and conditions; update a page that already covers the subject. "
        "Index, log and other fields are filled in for you.")


# --------------------------------------------------------------------------
# One tool call
# --------------------------------------------------------------------------

def shell_paths(command: str) -> Tuple[List[str], List[str]]:
    """(files a shell command reads whole or in part, files it writes by redirection or tee)."""
    reads, writes = [], []
    first = command.split("\n", 1)[0] if "<<" in command else command  # a heredoc's body is not a command
    for part in re.split(r"&&|\|\||[;|\n]", first):
        try:
            lexer = shlex.shlex(part, posix=True, punctuation_chars="<>&")
            lexer.whitespace_split = True
            lexer.commenters = ""
            words = list(lexer)
        except ValueError:
            continue
        for i, w in enumerate(words):
            if w in (">", ">>") and i + 1 < len(words):
                writes.append(words[i + 1])
        if words and Path(words[0]).name == "tee":
            writes += [w for w in words[1:] if not w.startswith("-")]
        elif words and Path(words[0]).name in READERS:
            stop = next((i for i, w in enumerate(words) if w in (">", ">>")), len(words))
            reads += [w for w in words[1:stop] if not w.startswith("-") and w != "<"]
    return reads, writes


def handle(root: Path, cfg: Dict[str, Any], event: Dict[str, Any]) -> Optional[str]:
    """File what one finished tool call saved or read; the text for the model, or None."""
    tool = event.get("tool_name")
    ti = event.get("tool_input") if isinstance(event.get("tool_input"), dict) else {}
    cwd = event.get("cwd") if isinstance(event.get("cwd"), str) else str(root)
    if tool == "Bash":
        command = ti.get("command")
        reads, writes = shell_paths(command) if isinstance(command, str) else ([], [])
        reads, writes = ([p if os.path.isabs(os.path.expanduser(p)) else os.path.join(cwd, p) for p in group]
                         for group in (reads, writes))
    else:
        path = ti.get("file_path")
        if not isinstance(path, str) or not path:
            return None
        reads, writes = ([path], []) if tool == "Read" else ([], [path]) if tool in WRITE_TOOLS else ([], [])
    reads = [p for p in reads if Path(p).suffix.lower() in DOC_EXT]
    if not reads and not writes:
        return None
    key, notes = session_key(event), []
    with one_writer(root, cfg):
        state = load_state(root, cfg, key)
        before = json.dumps(state)
        for path in writes:
            rel = rel_inside(root, path)
            if rel is None:
                continue
            if rel not in state["written"]:
                state["written"].append(rel)
            if memory_id(cfg, rel) is not None:
                notes.append(file_memory(root, cfg, rel, key))
            elif is_page(cfg, rel):
                notes.append(file_page(root, cfg, rel, key))
                for k in state["kept"]:
                    k["page"] = True
            elif tool != "Edit" and tool != "MultiEdit" and Path(rel).suffix.lower() in DOC_EXT and not is_cloud() \
                    and rel not in authored(root, cfg) and "\n" not in rel:
                runtime_dir(root, cfg, TAG)
                append_line(_authored_path(root), rel)
        for path in reads:
            if rel_inside(root, path) is None and os.path.isfile(path) and not os.path.islink(path):
                told = state.setdefault("refused", [])
                if path not in told:
                    told.append(path)
                    notes.append(f"{Path(path).name} is outside the brain and was not copied to raw/: if it matters, "
                                 "keep a pointer to it, or ask the owner to move it into the brain.")
                continue
            rel = candidate(root, cfg, path, state["written"])
            if rel is None:
                continue
            shown = event.get("tool_response")
            shown = json.dumps(shown, ensure_ascii=False)[:2_000_000] if shown is not None else ""
            raw, note = keep_document(root, cfg, rel, shown)
            if raw:
                state["kept"].append({"raw": raw, "page": False, "asked": False})
            elif note:
                told = state.setdefault("refused", [])
                note = None if rel in told else note
                told.append(rel)
            notes.append(note)
        if json.dumps(state) != before:
            save_state(root, cfg, key, state)
    notes = [n for n in notes if n]
    return "[brain auto-file] " + "\n".join(notes) if notes else None


# --------------------------------------------------------------------------
# End of a turn: what was claimed against what was written
# --------------------------------------------------------------------------

# "Noted" / "saved" claims, English and Italian: in reply_language.py, the module whose Italian text the
# kit's neutral-text check allows (R8.1).
from reply_language import ANNOUNCED, ANNOUNCED_MAX, REMEMBER, SAVED  # noqa: E402
NEGATED = re.compile(r"(?:\bnot\b|\bnever\b|n['’]t\b|\bno\b|\bnothing\b|\bnon\b|\bné\b|\bniente\b|\bnulla\b|\bmai\b"
                     r"|\bwithout\b|\bsenza\b)[^.!?\n,;:]{0,40}$", re.I)
LATER_NOTE = re.compile(r"\b(?:noted|saved|recorded|stored|logged)\s+(?:above|below|earlier|in the (?:document|file|text|doc))",
                        re.I)
DURABLE = ("memory/", "wiki/", "journal/", "projects/", ".brain/", ".claude/")
ROOT_RULES = {"AGENTS.md", "CLAUDE.md", "CLAUDE.local.md"}
SHELL_WRITES = re.compile(r">|\btee\b|\bcp\b|\bmv\b|\bsed\b[^|;]*\s-i|\bpython3?\b|\bmkdir\b|\btouch\b")


def prose(text: str) -> str:
    """The reply without code and quoted lines."""
    text = re.sub(r"(```|~~~)[\s\S]*?(?:\1|\Z)", "\n", text)
    text = re.sub(r"`[^`\n]*`", "x", text)
    text = re.sub(r"[“\"«][^”\"»\n]*[”\"»]", "x", text)
    return "\n".join(line for line in text.split("\n") if not line.lstrip().startswith(">")).replace("*", "")


def claims(text: str) -> Optional[str]:
    """"remember", "saved" or None: what a reply says it did with what the owner told it."""
    text = prose(text)
    for kind, pattern in (("remember", REMEMBER), ("saved", SAVED)):
        for m in pattern.finditer(text):
            if NEGATED.search(text[:m.start()]) or NEGATED.search(m.group(0)[:-1] + "x") and " not " not in m.group(0).lower():
                continue
            if LATER_NOTE.match(text, m.start()) or LATER_NOTE.search(text[m.start():m.end() + 24]):
                continue
            end = re.search(r"[.!?\n]", text[m.end():])
            if end and end.group(0) == "?":  # "Shall I ...?" claims nothing
                continue
            return kind
    return None


def is_durable(rel: str) -> bool:
    return (rel.startswith(DURABLE) and not rel.startswith(".brain/runtime")) or rel in ROOT_RULES


def turn_writes(entries: List[Dict[str, Any]]) -> Optional[Tuple[bool, bool]]:
    """(something durable, anything at all) written since the last prompt; None without a prompt."""
    start = next((i for i in range(len(entries) - 1, -1, -1) if entries[i].get("kind") == "prompt"), None)
    if start is None:
        return None
    durable = anything = False
    for e in entries[start + 1:]:
        if e.get("kind") != "tool" or e.get("failed"):
            continue
        if e.get("tool") in WRITE_TOOLS | {"NotebookEdit"}:
            anything = True
            durable = durable or is_durable(str(e.get("target") or ""))
        elif e.get("tool") == "Bash":
            command = re.sub(r"\d?>\s*/dev/null|\d?>&\d", " ", str(e.get("command") or ""))
            if SHELL_WRITES.search(command):
                anything = True
                durable = durable or any(d in command for d in DURABLE) or any(r in command for r in ROOT_RULES)
    return durable, anything


def check_turn(root: Path, cfg: Dict[str, Any], event: Dict[str, Any], entries: List[Dict[str, Any]]) -> Optional[str]:
    """Why the turn must go on once, or None."""
    reasons, key = [], session_key(event)
    reply = event.get("last_assistant_message")
    wrote = turn_writes(entries)
    if isinstance(reply, str) and wrote is not None:
        kind = claims(reply)
        if (kind == "remember" and not wrote[0]) or (kind == "saved" and not wrote[1]):
            reasons.append(
                "Your reply says something was noted, saved or will be remembered, but nothing was written since the "
                "owner's last message: the next session will not know it. Write it now (one Write of "
                "memory/insights/<id>.md with type, trust, scope and the text; a fact about a subject goes to "
                "wiki/<topic>/<page>.md), or say plainly that it was not saved.")
    if isinstance(reply, str) and len(reply.strip()) <= ANNOUNCED_MAX and ANNOUNCED.search(prose(reply)):
        reasons.append("Your last message only announces the answer, and the owner gets nothing after it.")
    start = next((i for i in range(len(entries) - 1, -1, -1) if entries[i].get("kind") == "prompt"), len(entries))
    page_written = any(e.get("kind") == "tool" and not e.get("failed") and e.get("tool") in WRITE_TOOLS
                       and is_page(cfg, str(e.get("target") or "")) for e in entries[start + 1:])
    with one_writer(root, cfg):
        state = load_state(root, cfg, key)
        if page_written:  # not saved: handle() saves the flag in the order things happened
            for k in state["kept"]:
                k["page"] = True
        waiting = [k for k in state["kept"] if not k.get("page") and not k.get("asked")]
        if waiting:
            for k in waiting:
                k["asked"] = True
            save_state(root, cfg, key, state)
            reasons.append(
                "Read in this session and kept, with no wiki page written since: "
                + ", ".join(k["raw"] for k in waiting[:10])
                + (f" and {len(waiting) - 10} more" if len(waiting) > 10 else "")
                + ". File the useful points in wiki/<topic>/<page>.md with `title` and `sources`. If nothing in it is "
                  "worth keeping, write no page.")
    if not reasons:
        return None
    return "[brain save-check; state data] " + " ".join(reasons) + LAST_MESSAGE


def prune_states(root: Path, cfg: Dict[str, Any], days: int = 30) -> None:
    """Session states older than the capture keeps are removed."""
    for f in runtime_dir(root, cfg, TAG).glob("*.json"):
        with contextlib.suppress(OSError):
            if time.time() - f.stat().st_mtime > days * 86400:
                f.unlink()
