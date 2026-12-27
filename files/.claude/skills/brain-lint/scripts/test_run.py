#!/usr/bin/env python3
"""Run the brain's test suite and record the real result in a ledger (migration 0049).

Why: "tests passed" written by a session is the session's own account. This script
reads the suite's exit code itself and appends one line to
`.brain/runtime.nosync/test-ledger/runs.jsonl`: time, full or partial run, exit code,
tests run and skipped, duration in seconds, and a hash of the files in scope. `brain_push.py` reads the
ledger when the config asks for it (`tests.required_for`).

What the ledger guards against: a mistaken report, not a hostile agent. The write
guard refuses direct writes to it, but the suite runs inside the Bash sandbox like
any session command, so sandboxed code could still reach the folder. A test can also
print what it likes: the ledger proves that the suite ran and how it exited, not that
the tests are good.

A run with zero tests fails. Output goes to `last-run.log` next to the ledger,
replaced by each run and named in the result.

Usage: python3 .claude/skills/brain-lint/scripts/test_run.py [--pattern test_x.py] [--root DIR]
Prints one JSON object; the exit code is 0 only when the suite passed.
"""
from __future__ import annotations

import argparse
import concurrent.futures
import datetime as dt
import os
import hashlib
import json
import math
import re
import subprocess
import sys
import time
from pathlib import Path

LEDGER = ".brain/runtime.nosync/test-ledger/runs.jsonl"
LAST_LOG = "last-run.log"
TIMES = ".brain/runtime.nosync/test-ledger/file-seconds.json"  # what the next run's order and parts come from
PART_SECONDS = 20  # a part shorter than this costs more in start-up than it saves
PART_TESTS = 25  # tests per part of a file never timed
FAIL_LINE_RE = re.compile(r"^(?:FAIL|ERROR): \S+ \(", re.M)
TEST_DEF_RE = re.compile(r"^\s*(?:async )?def test", re.M)
SUITE = ".brain/evals/hooks"
DEFAULT_SCOPE = [".claude", ".brain/evals"]
CONFIG_BLOCK_RE = re.compile(r"```json brain-config\n(.*?)\n```", re.S)


def read_conf(root: Path) -> dict:
    p = root / ".brain/config.md"
    m = CONFIG_BLOCK_RE.search(p.read_text(encoding="utf-8")) if p.is_file() else None
    try:
        conf = json.loads(m.group(1)) if m else {}
    except ValueError:
        return {}
    return conf if isinstance(conf, dict) else {}


def scope_of(conf: dict) -> list:
    tests = conf.get("tests") if isinstance(conf.get("tests"), dict) else {}
    return tests.get("scope") or DEFAULT_SCOPE


def content_hash(root: Path, conf: dict) -> str:
    """Hash of the tracked and new files in scope, as they are on disk now."""
    p = subprocess.run(["git", "--literal-pathspecs", "ls-files", "-co", "--exclude-standard", "-z", "--",
                        *scope_of(conf)], cwd=str(root), capture_output=True, check=True)
    h = hashlib.sha256()
    for rel in sorted({r for r in p.stdout.decode("utf-8", "surrogateescape").split("\0") if r}):
        if "agent-memory/" in rel:  # agents' own notes change while reviews run
            continue
        f = root / rel
        if f.is_file():
            h.update(rel.encode("utf-8", "surrogateescape") + b"\0" + f.read_bytes() + b"\0")
    return h.hexdigest()


def counts(output: str) -> dict:
    """The last "Ran N tests" and "skipped=N" of the output: a parallel run's summary comes last."""
    ran = re.findall(r"^Ran (\d+) tests?", output, re.M)
    skipped = re.findall(r"skipped=(\d+)", output)
    return {"ran": int(ran[-1]) if ran else 0, "skipped": int(skipped[-1]) if skipped else 0}


# One part of a test file: unittest's own discover, keeping every `of`-th test from the `part`-th. The total it
# prints is compared between the parts, so no test can fall between two of them.
PART_CODE = """import sys, unittest
part, of = int(sys.argv.pop(1)), int(sys.argv.pop(1))
def flat(suite):
    for t in suite:
        if isinstance(t, unittest.TestSuite):
            yield from flat(t)
        else:
            yield t
class Part(unittest.TestLoader):
    def discover(self, *a, **k):
        tests = list(flat(super().discover(*a, **k)))
        print(f"part {part} of {of}: {len(tests)} tests in the file", file=sys.stderr)
        return unittest.TestSuite(tests[part - 1::of])
unittest.main(module=None, argv=["unittest", "discover", *sys.argv[1:]], testLoader=Part())
"""
PART_TOTAL_RE = re.compile(r"^part \d+ of \d+: (\d+) tests in the file$", re.M)


def _one(root: Path, pattern: str | None, part: int = 1, of: int = 1) -> tuple:
    """(exit code, output, seconds) of one unittest process over the files `pattern` matches, or over one part."""
    cmd = [sys.executable, *(["-m", "unittest", "discover"] if of == 1 else ["-c", PART_CODE, str(part), str(of)]),
           "-s", SUITE] + (["-p", pattern] if pattern else [])
    t0 = time.monotonic()
    p = subprocess.run(cmd, cwd=str(root), capture_output=True, text=True)
    return p.returncode, p.stdout + p.stderr, round(time.monotonic() - t0, 1)


def file_exit(parts: list) -> int:
    """The exit code of a file from its parts' (exit code, output). A part left empty (exit 5) is no failure when
    another part ran tests; parts that counted different totals are one, since a test may have run in none."""
    bad = [code for code, _out in parts if code not in (0, 5)]
    if bad:
        return bad[0]
    if len(parts) > 1 and len({tuple(PART_TOTAL_RE.findall(out)[:1]) for _c, out in parts}) != 1:
        return 1
    return 0 if any(code == 0 for code, _out in parts) else 5


def file_block(name: str, parts: list) -> str:
    """The log of one file: one header with the file's own verdict, because install, migrate and the updater judge
    each file from it. A part that crashed, and parts that saw different tests, get an ERROR line with the bare file
    name: a FAIL in another part must not hide them, and the name must not change with the part."""
    code, secs = file_exit([p[:2] for p in parts]), round(sum(p[2] for p in parts), 1)
    text = f"== {name}: exit {code}, {secs} s ==\n"
    if len(parts) == 1:
        return text + parts[0][1]
    for i, (rc, out, s) in enumerate(parts, 1):
        text += f"-- part {i} of {len(parts)}: exit {rc}, {s} s --\n{out}"
        if rc not in (0, 5) and not FAIL_LINE_RE.search(out):
            text += f"ERROR: {name} (exit {rc})\n"
    if code == 1 and all(rc in (0, 5) for rc, _out, _s in parts):
        text += f"ERROR: {name} (exit 1)\nits parts did not see the same tests\n"
    return text


def read_times(root: Path) -> dict:
    """{file name: {"seconds", "tests"}} measured by the last runs; {} when there is none or it is unreadable."""
    try:
        got = json.loads((root / TIMES).read_text(encoding="utf-8"))
        return {n: {"seconds": float(t["seconds"]), "tests": int(t["tests"])} for n, t in got.items()}
    except (OSError, ValueError, KeyError, TypeError, AttributeError):
        return {}


def plan_units(root: Path, jobs: int, files: list) -> list:
    """[(file name, part, parts)] in the order to start them: never timed first, then the longest. A file longer
    than a quarter of one job's even share is split (2026-12-23: two files of 19 minutes set the length of the
    whole suite). A file never timed (a fresh install, CI) is split by its number of tests, largest file first."""
    times = read_times(root)
    share = max(PART_SECONDS, sum(times[f.name]["seconds"] for f in files if f.name in times) / (4 * jobs))
    units = []
    for f in sorted(files, key=lambda p: (-p.stat().st_size, p.name)):
        t = times.get(f.name)
        if t:
            of = max(1, min(jobs, t["tests"], math.ceil(t["seconds"] / share)))
        else:
            tests = len(TEST_DEF_RE.findall(f.read_text(encoding="utf-8", errors="replace")))
            of = max(1, min(jobs, math.ceil(tests / PART_TESTS)))
        units += [(t["seconds"] / of if t else math.inf, (f.name, part, of)) for part in range(1, of + 1)]
    return [u for _s, u in sorted(units, key=lambda x: -x[0])]


def _parallel(root: Path, pattern: str | None, jobs: int) -> tuple:
    """One process per test file, or per part of a slow one, `jobs` at a time (plan 0.3.64 item 11: the
    serial suite took ~50 min on 4 cores). Exit 0 only when every file exits 0; counts are summed
    into one "Ran N tests" line, and the log keeps each process's output with its own time."""
    files = [p for p in (root / SUITE).glob(pattern or "test*.py") if p.is_file()]
    if not files:
        return _one(root, pattern)
    units = plan_units(root, jobs, files)
    with concurrent.futures.ThreadPoolExecutor(max_workers=jobs) as pool:
        done = list(zip(units, pool.map(lambda u: _one(root, *u), units)))
    ran = sum(counts(out)["ran"] for _u, (_c, out, _s) in done)
    skipped = sum(counts(out)["skipped"] for _u, (_c, out, _s) in done)
    by_file: dict = {}
    for (name, _part, _of), result in done:  # equal seconds keep the parts of a file in order
        by_file.setdefault(name, []).append(result)
    codes = {name: file_exit([r[:2] for r in rs]) for name, rs in by_file.items()}
    failed = [(name, code) for name, code in codes.items() if code != 0]
    times = {n: t for n, t in read_times(root).items() if (root / SUITE / n).is_file()}
    times.update({name: {"seconds": round(sum(r[2] for r in rs), 1), "tests": sum(counts(r[1])["ran"] for r in rs)}
                  for name, rs in by_file.items() if codes[name] == 0})  # a failed run's time says little
    (root / TIMES).parent.mkdir(parents=True, exist_ok=True)
    tmp = (root / TIMES).with_suffix(f".{os.getpid()}.tmp")  # another session may be reading or writing it
    tmp.write_text(json.dumps(times, indent=0, sort_keys=True) + "\n", encoding="utf-8")
    os.replace(tmp, root / TIMES)
    summary = (f"Ran {ran} tests in {len(files)} files, {jobs} at a time (skipped={skipped})"
               + ("\nFAILED: " + ", ".join(n for n, _c in failed) if failed else "\nOK") + "\n")
    return (failed[0][1] if failed else 0), "".join(file_block(n, rs) for n, rs in by_file.items()) + summary, None


def run(root, pattern: str | None = None, conf: dict | None = None, jobs: int = 1) -> dict:
    root = Path(root).resolve()
    conf = read_conf(root) if conf is None else conf
    digest = content_hash(root, conf)
    started = dt.datetime.now().astimezone()
    t0 = time.monotonic()
    code, output, _secs = _parallel(root, pattern, jobs) if jobs > 1 else _one(root, pattern)
    seconds = round(time.monotonic() - t0, 1)  # measured, so durations quoted to {{OWNER}} come from here
    c = counts(output)
    rec = {"at": started.isoformat(timespec="seconds"), "full": pattern is None, "pattern": pattern,
           "exit": code, **c, "ok": code == 0 and c["ran"] > 0, "seconds": seconds, "jobs": jobs,
           "hash": digest}
    ledger = root / LEDGER
    ledger.parent.mkdir(parents=True, exist_ok=True)
    log = ledger.parent / LAST_LOG  # one file, replaced each run: nothing piles up in shared temp
    log.write_text(output, encoding="utf-8")
    with ledger.open("a", encoding="utf-8") as out:
        out.write(json.dumps(rec) + "\n")
    return {**rec, "log": str(log)}


def has_full_pass(root, conf: dict | None = None) -> bool:
    """True when the last full run of exactly the files now in scope passed."""
    root = Path(root).resolve()
    conf = read_conf(root) if conf is None else conf
    ledger = root / LEDGER
    if not ledger.is_file():
        return False
    digest = content_hash(root, conf)
    verdict = False
    for line in ledger.read_text(encoding="utf-8").splitlines():
        try:
            rec = json.loads(line)
        except ValueError:
            continue
        if isinstance(rec, dict) and rec.get("full") is True and rec.get("hash") == digest:
            verdict = rec.get("ok") is True
    return verdict


def suite_jobs(root: Path) -> int:
    """This machine's parallel test files (Pangea item 30); the CPU count if the profile fails."""
    try:
        sys.path.insert(0, str(Path(__file__).resolve().parent))
        import compute_profile
        return int(compute_profile.budgets(root)["suite_jobs"])
    except Exception:  # a broken profile never stops a test run
        return os.cpu_count() or 1


def expected_seconds(root) -> float | None:
    """The slowest of the last 3 full runs in the ledger: the duration to quote before a full run
    (a guess from the file count or another brain's run was off by 4x, 2026-11-26)."""
    ledger = Path(root).resolve() / LEDGER
    if not ledger.is_file():
        return None
    secs = []
    for line in ledger.read_text(encoding="utf-8").splitlines():
        try:
            rec = json.loads(line)
        except ValueError:
            continue
        if isinstance(rec, dict) and rec.get("full") is True and isinstance(rec.get("seconds"), (int, float)):
            secs.append(float(rec["seconds"]))
    return max(secs[-3:]) if secs else None


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--estimate", action="store_true",
                    help="print the expected full-run duration (slowest of the last 3) and exit")
    ap.add_argument("--pattern", help="only test files matching this (a partial run, not a full pass)")
    ap.add_argument("--root", default=str(Path(__file__).resolve().parents[4]))
    ap.add_argument("--jobs", type=int,
                    help="test files run at once, one process each (default: this machine's suite_jobs "
                         "from compute_profile.py; 1 = one process)")
    a = ap.parse_args(argv)
    if a.estimate:
        s = expected_seconds(a.root)
        print(json.dumps({"expected_seconds": s, "expected_minutes": None if s is None else round(s / 60)}))
        return 0
    if a.jobs is None:
        a.jobs = suite_jobs(Path(a.root))
    r = run(a.root, a.pattern, jobs=max(1, a.jobs))
    print(json.dumps(r, indent=1))
    return 0 if r["ok"] else (r["exit"] or 1)


if __name__ == "__main__":
    sys.exit(main())
