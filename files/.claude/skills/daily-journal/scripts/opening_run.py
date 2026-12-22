#!/usr/bin/env python3
"""The deterministic part of the daily-journal opening in one command (Pangea 0.3.74, C1).

Usage (from the brain root, as a bare command):
  opening_run.py <action_id> [--root DIR]

Consumes the opening record, runs the read-only scans and the log trim side by side, completes the
record, and prints one JSON object with only what needs the model:
  ok                 false when the record was refused (`refused` says why); then nothing else ran
  nothing_to_report  true: no briefing, answer the owner
  findings           [{source, detail}]; `previous_journal` holds what the last day left open
  to_log             facts for the next journal Log line, never for the owner
  failed             [{source, error}]: a script that broke; the others ran all the same
  previous_journal   path of the last day's page, or null
  completed          the record is completed; false with `not_completed` (why): the rest still holds

It runs outside the Bash sandbox, so it starts only scripts of its own brain: a `--root` that is another
folder is refused. Exit 0, or 1 when the record is refused or not completed.
"""
from __future__ import annotations

import argparse
import json
import os
import re
import subprocess
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

ROOT = Path(__file__).resolve().parents[4]
sys.path.insert(0, str(ROOT / ".claude" / "hooks" / "_lib"))

from brain_common import journal_rel, list_journal_dates, load_config, now_local, runtime_dir  # noqa: E402

SCANS_S = 80  # all the scans together: under the Bash tool's 120 s, which would kill a consumed opening
STATE_S = 15
STATE = "daily-journal/scripts/journal_state.py"
OPEN_ITEM_RE = re.compile(r"^- \[ \] (.+)$", re.M)
EMPTY_RE = re.compile(r"^[-*\s]*(none|nothing|nessun\w*)?( new)?[\s.]*$", re.I)
DETAIL_LINES = 12  # per section of the previous page; the rest is one read away
SCRIPTS = {  # whole file names: test_guard_protection_list follows them
    "upkeep_scan": ("daily-journal/scripts/upkeep_scan.py", []),
    "storage_scan": ("daily-journal/scripts/storage_scan.py", []),
    "log_trim": ("daily-journal/scripts/log_trim.py", []),
    "compute_profile": ("brain-lint/scripts/compute_profile.py", ["show"]),
    "golden_results": ("brain-lint/scripts/golden_results.py", ["anchor-due"]),
    "memory_lint": ("brain-memory/scripts/memory_lint.py", ["--json"]),
    "night_consolidate": ("brain-memory/scripts/night_consolidate.py", ["status"]),
}


def call(script: str, args: list, end: float) -> dict:
    """The script's JSON object; ValueError with a short reason when it gave none by `end` (monotonic
    seconds) or reports its own failure."""
    try:
        p = subprocess.run([sys.executable, str(ROOT / ".claude" / "skills" / script), *args], cwd=ROOT,
                           capture_output=True, text=True, env={**os.environ, "CLAUDE_PROJECT_DIR": str(ROOT)},
                           timeout=max(0.1, end - time.monotonic()))
    except subprocess.TimeoutExpired:
        raise ValueError("no answer in time") from None
    except OSError as exc:
        raise ValueError(str(exc)) from None
    try:
        data = json.loads(p.stdout)
    except ValueError:
        data = None
    if not isinstance(data, dict):
        last = (p.stderr.strip() or p.stdout.strip() or "no output").splitlines()[-1]
        raise ValueError(f"exit {p.returncode}: {last[:300]}")
    if data.get("error") or (data.get("ok") is False and "refused" not in data):
        raise ValueError(str(data.get("error") or f"ok: false, exit {p.returncode}")[:300])
    return data


def open_items(path: Path) -> list:
    try:
        return OPEN_ITEM_RE.findall(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError):
        return []


def upkeep(d: dict, cfg: dict, pages: str):
    # a stale memory is re-checked only when it is about to drive a decision (§ Upkeep): nothing to do now
    due = [x for x in d.get("due") or [] if x.get("id") != "memory-review"]
    if due or d.get("broken"):
        return {"mode": d.get("mode"), "due": due, "broken": d.get("broken") or [],
                "after_idle": d.get("after_idle"), "idle_days": d.get("idle_days")}, None
    return None, None


def storage(d: dict, cfg: dict, pages: str):
    out = {}
    if d.get("low_space"):
        out["low_space"] = f"{d.get('free_gb')} GB free"
    if d.get("stale"):
        out.update(stale_temp_folders=len(d["stale"]), stale_mb=d.get("stale_mb"), delete_command=d.get("delete_command"))
    return out or None, None


def trimmed(d: dict, cfg: dict, pages: str):
    gone = {k: v for k, v in d.items() if k.endswith("_removed") and v}
    return None, gone or None


def compute(d: dict, cfg: dict, pages: str):
    if not d.get("remeasured"):
        return None, None
    prof = d.get("profile") or {}
    told = {"why": d.get("why"), **{k: prof[k] for k in ("suite_jobs", "mutation_jobs", "mutation_max") if k in prof}}
    return (told, None) if d.get("why") == "machine changed" else (None, told)


def golden(d: dict, cfg: dict, pages: str):
    return (d.get("reason") or "due") if d.get("due") else None, None


def memory(d: dict, cfg: dict, pages: str):
    found = list(d.get("errors") or []) + [w for w in d.get("warnings") or [] if "stale (review_due_at" not in w]
    return found or None, None


def night(d: dict, cfg: dict, pages: str):
    out = {k: d[k] for k in d if k.startswith("last_") and k.endswith("error") and d[k]}
    if d.get("failures"):
        out["failures"] = d["failures"]
    reports = sorted(runtime_dir(ROOT, cfg, "night").glob(f"{d.get('mode')}-*.md"))
    if reports and reports[-1].name not in pages:
        out["unread_report"] = reports[-1].relative_to(ROOT).as_posix()
        out.update({k: d[k] for k in ("good_shadow", "promoted_at") if d.get(k)})
    items = open_items(ROOT / "memory" / "night-review.md")
    if items:
        out["open_review_items"] = len(items)
    return {"mode": d.get("mode"), **out} if out else None, None


READERS = {"upkeep_scan": upkeep, "storage_scan": storage, "log_trim": trimmed, "compute_profile": compute,
           "golden_results": golden, "memory_lint": memory, "night_consolidate": night}


def left_open(text: str) -> dict:
    """What the previous page leaves for today: its carries and the two sections a close fills."""
    found = {"carries": re.findall(r"^\s*- Carries:\s*(.+)$", text, re.M)}
    for title in ("Next actions", "Open questions"):
        m = re.search(rf"^## {title}[ \t]*\n(.*?)(?=^## |\Z)", text, re.M | re.S)
        found[title.lower().replace(" ", "_")] = m.group(1).splitlines() if m else []
    out = {}
    for key, lines in found.items():
        lines = [x.rstrip() for x in lines if not EMPTY_RE.match(x)]
        if lines:
            more = len(lines) - DETAIL_LINES
            out[key] = lines[:DETAIL_LINES] + ([f"... {more} more lines in the page"] if more > 0 else [])
    return out


def state(*args) -> dict:
    """journal_state.py's answer; a broken call is a refusal with its reason."""
    try:
        return call(STATE, list(args), time.monotonic() + STATE_S)
    except ValueError as exc:
        return {"ok": False, "refused": str(exc)}


def last_pages(cfg: dict) -> tuple:
    """(path and text of the last day's page or None and "", text of the last 8 pages together)."""
    today = now_local(cfg).date()
    rel, last, pages = None, "", ""
    for d in [d for d in list_journal_dates(ROOT, cfg) if d < today][-7:] + [today]:
        try:
            page = (ROOT / journal_rel(d)).read_text(encoding="utf-8")
        except (OSError, UnicodeDecodeError):
            continue
        pages += page
        if d != today:
            rel, last = journal_rel(d), page
    return rel, last, pages


def scan(cfg: dict, pages: str, res: dict) -> None:
    """Run the scripts side by side and sort their answers into `findings`, `to_log` and `failed`."""
    end = time.monotonic() + SCANS_S
    names = [n for n in SCRIPTS if n != "night_consolidate" or (cfg.get("night") or {}).get("mode", "off") != "off"]
    with ThreadPoolExecutor(max_workers=4) as pool:
        runs = {n: pool.submit(call, *SCRIPTS[n], end) for n in names}
    for n in names:
        try:
            finding, to_log = READERS[n](runs[n].result(), cfg, pages)
        except Exception as exc:  # one broken script never stops the opening
            res["failed"].append({"source": n, "error": str(exc) or type(exc).__name__})
            continue
        if finding:
            res["findings"].append({"source": n, "detail": finding})
        if to_log:
            res["to_log"].append({"source": n, "detail": to_log})


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="daily-journal opening, the deterministic part")
    ap.add_argument("action_id")
    ap.add_argument("--root", default=str(ROOT))
    a = ap.parse_args(argv)
    res = {"ok": False, "nothing_to_report": False, "findings": [], "to_log": [], "failed": [],
           "previous_journal": None, "completed": False}

    def done() -> int:
        print(json.dumps(res, ensure_ascii=False, indent=1))
        return 0 if res["ok"] else 1

    if Path(a.root).resolve() != ROOT:
        res["refused"] = f"this command opens only its own brain, {ROOT}"
        return done()
    took = state("consume", a.action_id)
    if not took.get("ok"):
        res["refused"] = took.get("refused")
        return done()
    if took.get("superseded_by"):  # another session's run already serves this day
        res.update(ok=True, nothing_to_report=True, superseded_by=took["superseded_by"])
        return done()
    if (took.get("record") or {}).get("event") != "open":
        res["refused"] = "not an opening record: it is now consumed, go on with § Closing step 2"
        return done()

    cfg = load_config(ROOT)
    res["previous_journal"], last, pages = last_pages(cfg)
    detail = left_open(last)
    if detail:
        res["findings"].append({"source": "previous_journal", "detail": detail})
    scan(cfg, pages, res)
    if (cfg.get("upkeep") or {}).get("delicate") == "ask":
        items = open_items(ROOT / ".brain" / "prune-proposals.md")
        if items:
            res["findings"].append({"source": "prune_proposals", "detail": items})
    own = (cfg.get("journal") or {}).get("opening_checks")  # a brain's own checks, read and run by the model
    if own and (ROOT / str(own)).is_file():
        res["findings"].append({"source": "own_checks", "detail": own})

    end = state("complete-open", a.action_id)
    res["completed"] = res["ok"] = bool(end.get("ok"))
    if not end.get("ok"):  # not `refused`: that stops the opening, and the findings above still hold
        res["not_completed"] = end.get("refused")
    res["nothing_to_report"] = res["ok"] and not res["findings"] and not res["failed"]
    return done()


if __name__ == "__main__":
    sys.exit(main())
