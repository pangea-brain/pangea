#!/usr/bin/env python3
"""`.brain/config.md` merged by key for the Pangea updater, never a conflict (0.3.72 R2).

Owner rule (2026-12-14): nothing blocks an update, an install or a migration. Split out
of pangea_update.py, which is over its size cap. The JSON block: owner values win, keys
new in the release are added, a key the owner removed stays removed, a list the owner
changed is kept whole. The prose around it goes through `git merge-file`; the
frontmatter `kernel_version` and `updated_at` take the release's values, also with no
known base, where the owner's prose stays as it is and only new keys are added.

Stdlib only.
"""
from __future__ import annotations

import json
import re
import subprocess
import tempfile
from pathlib import Path

CONFIG_BLOCK_RE = re.compile(r"```json brain-config\n(.*?)\n```", re.S)
FRONT_RE = re.compile(r"\A---\n(.*?\n)---\n", re.S)
FRONT_KEYS = ("kernel_version", "updated_at")
# Stands in for the settings block while the prose is merged: printable, so git merge-file treats the files
# as text and merges them (a NUL byte made it call them binary and keep the owner's side whole).
BLOCK_MARK = "@@PANGEA-CONFIG-BLOCK@@"
_MISSING = object()


def _canon(x) -> str:
    return json.dumps(x, sort_keys=True, ensure_ascii=False)


def merge_values(o, b, k):
    """Owner o, base b (_MISSING: unknown), kernel k. Dicts by key; anything else (lists included) is the
    kernel's only when the owner left it as the base had it."""
    if isinstance(o, dict) and isinstance(k, dict):
        b = b if isinstance(b, dict) else {}
        out = {}
        for key, ov in o.items():
            if key in k:
                out[key] = merge_values(ov, b.get(key, _MISSING), k[key])
            elif key not in b or _canon(ov) != _canon(b[key]):
                out[key] = ov  # the owner's own key, or one the kernel dropped after the owner changed it
        for key, kv in k.items():
            if key not in o and key not in b:  # new in the release; a key the owner removed stays removed
                out[key] = kv
        return out
    if b is not _MISSING and _canon(o) == _canon(b):
        return k
    return o


def _front(text: str, release: str) -> str:
    """text with the release's kernel_version and updated_at lines in its frontmatter."""
    mr, mt = FRONT_RE.match(release), FRONT_RE.match(text)
    if not mr or not mt:
        return text
    body = mt.group(1)
    for key in FRONT_KEYS:
        line = re.search(rf"(?m)^{key}:.*$", mr.group(1))
        if not line:
            continue
        if re.search(rf"(?m)^{key}:.*$", body):
            body = re.sub(rf"(?m)^{key}:.*$", lambda _m: line.group(0), body, count=1)
        else:
            body += line.group(0) + "\n"
    return text[:mt.start(1)] + body + text[mt.end(1):]


def _merge_text(o: str, b: str | None, k: str) -> str:
    if b is None or o == k or b == k:  # no base: the owner's prose, never guessed over
        return o
    if o == b:
        return k
    with tempfile.TemporaryDirectory() as d:
        for name, data in (("o", o), ("b", b), ("k", k)):
            Path(d, name).write_text(data, encoding="utf-8")
        p = subprocess.run(["git", "merge-file", "-p", "o", "b", "k"], cwd=d, capture_output=True)
    return p.stdout.decode("utf-8") if p.returncode == 0 else o  # prose both edited apart: the owner's


def merge_config(ours: bytes, base: bytes | None, theirs: bytes) -> bytes | None:
    """The merged config.md, or None when a side's settings block does not parse."""
    try:
        o, k = ours.decode("utf-8"), theirs.decode("utf-8")
        b = base.decode("utf-8") if base is not None else None
    except UnicodeDecodeError:
        return None
    texts = [o, b, k]
    ms = [CONFIG_BLOCK_RE.search(x) if x is not None else None for x in texts]
    if not ms[0] or not ms[2]:
        return None
    vals = []
    for i, m in enumerate(ms):
        try:
            vals.append(json.loads(m.group(1)) if m else _MISSING)
        except ValueError:
            if i != 1:
                return None
            vals.append(_MISSING)  # an unreadable base: a two-way merge
    if any(BLOCK_MARK in x for x in texts if x is not None):
        return None  # the marker's own text in a file: no safe merge (the caller keeps the owner's file)
    prose = [None if x is None or not m else x[:m.start(1)] + BLOCK_MARK + x[m.end(1):] for x, m in zip(texts, ms)]
    # round 3 (finding 6): kernel_version and updated_at take the release's values, with or without a known base
    prose = [None if x is None else _front(x, k) for x in prose]
    text = _merge_text(prose[0], prose[1], prose[2])
    if text.count(BLOCK_MARK) != 1:
        text = prose[0]
    ind = re.search(r'^\{\n( +)\S', ms[2].group(1) + "\n")
    block = json.dumps(merge_values(vals[0], vals[1], vals[2]), indent=len(ind.group(1)) if ind else 2,
                       ensure_ascii=False)
    return text.replace(BLOCK_MARK, block).encode("utf-8")
