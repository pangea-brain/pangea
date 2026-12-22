#!/usr/bin/env python3
"""PostToolUse hook: one write saves a memory or a wiki page, and a document that is read is kept.

Migration 0088 ({{OWNER}}, 2026-12-20). On a Write or Edit of `memory/insights/<id>.md` or a wiki page
it fills the missing standard fields, adds the index line and the log entry. On the Read of a document
of the owner's inside the brain it copies the file to `raw/owner/` with its record and tells the model
to file the useful points. Bash is covered for plain readers (cat, head, sed) and redirections.
Logic and limits: `_lib/auto_file.py`. Fail-open and silent: a tool call is never blocked.
"""
from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent / "_lib"))

from brain_common import emit, find_root, load_config, log_hook_error, read_stdin_json  # noqa: E402


def main() -> int:
    try:
        event = read_stdin_json()
        if event.get("hook_event_name") != "PostToolUse":
            return 0
        import auto_file
        root = find_root(event)
        cfg = load_config(root)
        if not auto_file.settings(cfg)["enabled"]:
            return 0
        note = auto_file.handle(root, cfg, event)
        if note:
            emit({"hookSpecificOutput": {"hookEventName": "PostToolUse", "additionalContext": note}})
    except Exception as exc:  # noqa: BLE001 - logged for the night error pass, never shown to the owner
        log_hook_error("auto-file", f"{type(exc).__name__}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
