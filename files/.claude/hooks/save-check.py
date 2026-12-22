#!/usr/bin/env python3
"""UserPromptSubmit and Stop hook: save in the same turn, and no false "noted".

Migration 0088 ({{OWNER}}, 2026-12-20). At each prompt it adds one short line: what must outlive the reply
is written now. At the end of a turn it compares what the reply claims ("noted", "lo ricorderò") with
what `capture.py` recorded since the last prompt; a claim with nothing written, a document kept in
raw/ with no wiki page, or a last message that only announces the answer, continues the turn once. Never on `stop_hook_active`, never in a cloud session,
so it cannot loop. Logic: `_lib/auto_file.py`. Fail-open and silent.
"""
from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent / "_lib"))

from brain_common import emit, find_root, is_cloud, load_config, log_hook_error, read_stdin_json, runtime_path  # noqa: E402

LINE = ("[brain] If this message states something a later session needs (a decision, preference, rule, constraint "
        "or changed fact), also in passing, write it to its place in this turn (AGENTS.md § 10).")


def main() -> int:
    try:
        event = read_stdin_json()
        name = event.get("hook_event_name")
        if name not in ("UserPromptSubmit", "Stop"):
            return 0
        import auto_file
        import observations
        root = find_root(event)
        cfg = load_config(root)
        if not auto_file.settings(cfg)["enabled"]:
            return 0
        if name == "UserPromptSubmit":
            prompt = event.get("prompt")
            if isinstance(prompt, str) and prompt.strip():
                emit({"hookSpecificOutput": {"hookEventName": name, "additionalContext": LINE}})
            if not is_cloud():
                auto_file.prune_states(root, cfg)  # session states older than 30 days
            return 0
        if event.get("stop_hook_active") is True or is_cloud():
            return 0
        key = observations.session_key(event.get("session_id"))
        record = runtime_path(root, "observations", "pending", f"{key}.jsonl")
        entries = observations.read_entries(record) if key and record.is_file() else []
        reason = auto_file.check_turn(root, cfg, event, entries)
        if reason:
            emit({"decision": "block", "reason": reason})
    except Exception as exc:  # noqa: BLE001 - logged for the night error pass, never shown to the owner
        log_hook_error("save-check", f"{type(exc).__name__}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
