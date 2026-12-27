#!/usr/bin/env python3
"""Commit and push the brain behind blocking pre-checks (scope § 19, AGENTS.md § 13).

Usage (from the brain root, as a bare command: it is in sandbox.excludedCommands):
  brain_push.py check [--expect-head SHA]
  brain_push.py run [--expect-head SHA] [--only PATH ...] [--log '<line>' ...] -m '<subject>'
                [-m '<paragraph>' ...] [--co-author NAME]
  brain_push.py hold --minutes N --why '<reason>'
  brain_push.py release

Alone, on one line, in single quotes: a line break or an <address> in the command is refused by
the permission rules (36 of 37 refused commits in the 0.3.75 eval), so the
Co-Authored-By line is asked for with --co-author, never written in -m.

run waits up to LOCK_WAIT_S (5 min) for a parallel session's push to end, so
a caller sets its tool timeout above that (Claude Code Bash: timeout 600000).

--only: commit just these paths (repeatable; a directory covers its
contents). Use it whenever a parallel session of this brain is live
(`ListAgents`): changes outside the list are its work and stay unstaged.

--log: add `- <line>` at the end of `## Log` in today's open journal page and
commit the page with the --only paths: one command for the work and its journal
line. When nothing is committed the page goes back as it was; an entry that is
already the last one is not repeated (a rerun after a failed push).

--expect-head: the HEAD this session last saw (its own last commit, or HEAD
at session start). A mismatch means another session committed meanwhile:
the check fails and nothing is staged (learn-020).

`check` is the dry run: it runs every pre-check and lists the would-be commit
set without touching the index. `run` runs the same pre-checks, stages
everything (`git add -A`), re-checks the staged set, commits if anything
changed, and (in `push` mode) pushes the current branch and verifies that the
remote branch equals HEAD. On a refusal after staging the index is reset
(`git reset -q`).

`hold` refuses every `check` and `run` of this brain for N minutes (1 to 1440), for
work no other session may commit in the middle of (an upgrade); it waits for a
running push first and ends by itself. A hold already on is not replaced; `release`,
by the session that set it, ends it early. The hold is
<runtime>/git-hold.json; one that cannot be read refuses too. It binds this
script only: a bare `git commit` does not see it (learn-072).

Git mode (from `.brain/config.md`): `push` when `git.push_on_close` is true;
`local` when it is not but `git.commit_on_close` is true (a brain without a
remote: commit only, never push); `off` otherwise (stop switch; every run is
refused).

Blocking pre-checks: no hold is on; the mode is not `off` (switch); HEAD is on a branch;
brain_lint --pre-push has no errors (secret scan, iCloud conflicts, git fsck);
no forbidden path is tracked or in the commit set (runtime, auto memory, local
settings, secret-like files, `sensitivity: restricted`). In `push` mode also:
the push remote URL equals `git.remote_url`; the remote is private
(`gh api repos/…`) when `git.require_private_remote`.

Output is JSON on stdout; exit 0 on success, 1 on refusal or failure, 2 on
usage error. Never force-pushes, never rewrites history.
"""
from __future__ import annotations

import argparse
import datetime as dt
import json
import os
import re
import subprocess
import sys
import time
import unicodedata
from pathlib import Path

HERE = Path(__file__).resolve()
sys.path.insert(0, str(HERE.parents[3] / "hooks" / "_lib"))
sys.path.insert(0, str(HERE.parents[2] / "brain-lint" / "scripts"))

from brain_common import BrainError, find_root, is_cloud, load_config, now_local, parse_frontmatter  # noqa: E402
from brain_common import atomic_write, iso, journal_path, journal_status, runtime_path  # noqa: E402
from secret_patterns import SECRET_FILE_RE  # noqa: E402
import brain_lint  # noqa: E402
import test_run  # noqa: E402
import lock  # noqa: E402

LOCK_WAIT_S = 300  # how long a push waits for a parallel session's push before refusing
LOCK_POLL_S = 5
HOLD_FILE = "git-hold.json"
HOLD_MAX_MIN = 24 * 60

FORBIDDEN_PREFIXES = (".brain/runtime.nosync/", "memory/auto/")
FORBIDDEN_FILES = {".claude/settings.local.json", "CLAUDE.local.md"}
GITHUB_RE = re.compile(r"github\.com[:/]([\w.-]+/[\w.-]+?)(?:\.git)?/?$")


class PushError(Exception):
    pass


def out(obj, code=0):
    print(json.dumps(obj, ensure_ascii=False, indent=2))
    return code


def git(root, *args, check=True, timeout=120):
    r = subprocess.run(["git", "-C", str(root), *args], capture_output=True, text=True, timeout=timeout)
    if check and r.returncode != 0:
        lines = (r.stdout + r.stderr).strip().splitlines()
        raise PushError(f"git {args[0]} failed (exit {r.returncode}): " + " | ".join(lines[:5]))
    return r


def remote_visibility(remote_url):
    """Repository visibility from GitHub (`PRIVATE`, `PUBLIC`, `INTERNAL`)."""
    m = GITHUB_RE.search(remote_url)
    if not m:
        raise PushError(f"cannot verify visibility: not a GitHub remote ({remote_url})")
    # REST, not `gh repo view`: GraphQL is refused in Claude Code cloud sessions (2026-10-11).
    try:
        r = subprocess.run(["gh", "api", f"repos/{m.group(1)}", "--jq", ".visibility"],
                           capture_output=True, text=True, timeout=60)
    except (OSError, subprocess.TimeoutExpired) as exc:
        raise PushError(f"gh api failed: {exc}")
    if r.returncode != 0:
        lines = (r.stdout + r.stderr).strip().splitlines()
        raise PushError(f"gh api failed (exit {r.returncode}): " + " | ".join(lines[:3]))
    return r.stdout.strip().upper()


def same_remote(a, b):
    """Remote URLs equal up to a trailing `.git` or slash (cloud clones drop `.git`)."""
    norm = lambda u: re.sub(r"(\.git)?/?$", "", (u or "").strip())
    return bool(a) and norm(a) == norm(b)


def under(path, only):
    """True when `only` is empty or `path` equals or lies under one of its entries."""
    return not only or any(path == o.rstrip("/") or path.startswith(o.rstrip("/") + "/") for o in only)


def fold(path):
    """A path without case and accent-form differences, which a Mac disk ignores and Git does not."""
    return unicodedata.normalize("NFC", path).casefold()


def only_paths(root, given):
    """`--only` values as Git writes them (from the root, no `./`): `./x` or an absolute path once
    matched nothing, and the run answered ok with nothing committed. [] means every change."""
    out_ = []
    for o in given:
        if not o.strip():  # an empty variable must not mean "everything"
            raise PushError("only: an empty path")
        head, tail = os.path.split(o.rstrip("/") or "/")
        full = os.path.join(os.path.realpath(head), tail) if os.path.isabs(o) else os.path.join(root, o)
        out_.append(os.path.relpath(full, root))
    return [] if "." in out_ else out_


def change_set(root, only=None):
    """Paths `git add -A` would stage: [(XY, path)]; renames appear as delete + add.
    With `only`, just the paths under those entries (learn-045: parallel sessions)."""
    raw = git(root, "status", "--porcelain=v1", "-z", "--untracked-files=all", "--no-renames").stdout
    parts, items, i = raw.split("\0"), [], 0
    while i < len(parts):
        entry = parts[i]
        i += 1
        if not entry:
            continue
        xy, path = entry[:2], entry[3:]
        if "R" in xy or "C" in xy:
            i += 1  # the original path follows
        if under(path, only):
            items.append((xy, path))
    return items


def forbidden_reasons(root, paths):
    """One message per path that must never be committed."""
    found = []
    for rel in paths:
        if rel.startswith(FORBIDDEN_PREFIXES) or rel in FORBIDDEN_FILES:
            found.append(f"local state: {rel}")
        elif SECRET_FILE_RE.search(rel):
            found.append(f"secret-like file: {rel}")
        elif rel.endswith(".md") and (root / rel).is_file():
            try:
                fm, _ = parse_frontmatter((root / rel).read_text(encoding="utf-8"))
            except (BrainError, UnicodeDecodeError, OSError):
                continue
            if fm and str(fm.get("sensitivity", "")).strip() == "restricted":
                found.append(f"sensitivity restricted: {rel}")
    return found


def git_mode(cfg):
    """`push`, `local` (commit without a remote) or `off` (stop switch)."""
    g = cfg.get("git", {})
    if g.get("push_on_close") is True:
        return "push"
    return "local" if g.get("commit_on_close") is True else "off"


def size_log_detail(root, cfg, changes):
    """(ok, detail) of the `size_log` check, or None when it does not apply (migration 0079):
    a commit holding production code must add a row to the review size log."""
    review = cfg.get("review") if isinstance(cfg.get("review"), dict) else {}
    rel, code_paths = review.get("size_log"), review.get("code_paths")
    if not isinstance(rel, str) or not rel or not (root / rel).is_file() or not isinstance(code_paths, list):
        return None

    def production(path):
        parts = Path(path).parts
        return (path.endswith(".py") and "__pycache__" not in parts and not parts[-1].startswith("test_")
                and "tests" not in parts[:-1]
                and any(parts[:len(Path(c).parts)] == Path(c).parts for c in code_paths if isinstance(c, str)))

    if not any(production(p) and "D" not in xy for xy, p in changes):
        return None
    xy = next((x for x, p in changes if p == rel), None)
    if xy == "??":
        rows = [ln for ln in (root / rel).read_text(encoding="utf-8").splitlines() if ln.startswith("| 2")]
    elif xy is not None:
        rows = [ln for ln in git(root, "diff", "--no-color", "HEAD", "--", rel).stdout.splitlines() if ln.startswith("+| 2")]
    else:
        rows = []
    return (True, f"{len(rows)} new size-log row(s)") if rows else (
        False, f"code change without a new row in {rel}: run code_size_log.py add")


def hold_reason(root, cfg):
    """Why commits and pushes are held now, or None. A hold that cannot be read holds (fail closed)."""
    path = runtime_path(root, HOLD_FILE)
    try:
        doc = json.loads(path.read_text(encoding="utf-8"))
        until = dt.datetime.fromisoformat(doc["until"])
        if until.tzinfo is None:
            raise ValueError("`until` has no UTC offset")
    except FileNotFoundError:
        return None
    except (OSError, ValueError, KeyError, TypeError) as exc:
        return f"{path} cannot be read ({type(exc).__name__}: {exc}); `brain_push.py release` removes it"
    if until <= now_local(cfg):
        return None
    return f"held until {iso(until)}: {doc.get('why') or 'no reason given'}; wait for it: only the session that set it may release it"


def precheck(root, cfg, expect_head=None, only=None):
    """Run every blocking pre-check; returns (checks, context)."""
    g = cfg.get("git", {})
    checks, ctx = [], {"git_mode": git_mode(cfg)}

    def add(name, ok, detail=""):
        checks.append({"check": name, "ok": bool(ok), "detail": detail})

    if expect_head:  # learn-020: another session committed since this one last saw HEAD
        head = git(root, "rev-parse", "HEAD", check=False).stdout.strip()
        exp = expect_head.strip().lower()
        add("expected_head", len(exp) >= 7 and head.startswith(exp),
            f"HEAD {head[:7]}" + ("" if head.startswith(exp) else
                                  f", expected {exp[:7]}: another session committed? stop and ask {{OWNER}}"))

    held = hold_reason(root, cfg)
    if held:
        add("hold", False, held)
    add("switch", ctx["git_mode"] != "off", {
        "push": "git.push_on_close is true",
        "local": "git.push_on_close is not true; git.commit_on_close is true (commit only, no push)",
        "off": "git.push_on_close and git.commit_on_close are not true"}[ctx["git_mode"]])
    branch = git(root, "symbolic-ref", "--short", "-q", "HEAD", check=False).stdout.strip()
    ctx["branch"] = branch
    add("branch", bool(branch), branch or "detached HEAD")
    if is_cloud():  # cloud mode R3.1: a cloud session never commits or pushes main; the Mac merges it
        ctx["cloud_main"] = branch == "main"
        add("cloud_mode", not ctx["cloud_main"], CLOUD_MAIN if ctx["cloud_main"] else
            f"cloud session on {branch or 'detached HEAD'}: pushes this branch, the Mac merges it")
    remote = g.get("push_remote") or "origin"
    ctx["remote"] = remote
    url = git(root, "remote", "get-url", remote, check=False).stdout.strip()
    expected = g.get("remote_url")
    if ctx["git_mode"] != "local":
        ok = same_remote(url, expected)
        add("remote_url", ok, url if ok else f"{remote} is {url or 'missing'}, config expects {expected}")
    try:
        errors, warnings = brain_lint.check(root, False, now_local(cfg).date(), pre_push=True)
        add("brain_lint", not errors, f"{len(errors)} errors, {len(warnings)} warnings"
            + ("".join(f"; {e}" for e in errors[:5])))
    except Exception as exc:  # a crashing lint is a failed check
        add("brain_lint", False, f"lint crashed: {exc}")
    if ctx["git_mode"] == "local":  # nothing leaves the machine: no remote checks
        pass
    elif g.get("require_private_remote", True):
        try:
            vis = remote_visibility(url or expected or "")
            add("private_remote", vis == "PRIVATE", vis)
        except PushError as exc:
            add("private_remote", False, str(exc))
    else:
        add("private_remote", True, "not required by config")
    tracked = [p for p in git(root, "ls-files", "-z").stdout.split("\0") if p]
    changes = change_set(root, only)
    ctx["changes"] = changes
    if only:
        every = change_set(root)
        others = len(every) - len(changes)
        known = {*tracked, *(p for _, p in every)}
        lost = [o for o in only if o.startswith("..") or not any(under(p, [o]) for p in known) and (
            # `Journal/x.md` exists on a Mac disk, but Git calls it `journal/x.md`
            any(under(fold(p), [fold(o)]) for p in known) or not (os.path.lexists(root / o)
            # deleted and committed before: a retry after a failed push names it again
            or git(root, "--literal-pathspecs", "log", "-1", "--format=%h", "--", o, check=False).stdout.strip()))]
        add("only", not lost, f"no such path in the brain: {', '.join(lost)}" if lost else
            f"{len(changes)} paths in scope, {others} left out (other sessions' work)")
    bad = forbidden_reasons(root, sorted(set(tracked) | {p for _, p in changes}))
    add("commit_set", not bad, "; ".join(bad[:10]) or f"{len(changes)} changed paths")
    tests = cfg.get("tests") if isinstance(cfg.get("tests"), dict) else {}
    required = tests.get("required_for") or []
    if required and any(under(p, required) for _, p in changes):  # migration 0049
        passed = test_run.has_full_pass(root, cfg)
        add("tests", passed, "the last full suite run of these files passed" if passed else
            "these files have no passing full run in the ledger: run test_run.py")
    size = size_log_detail(root, cfg, changes)
    if size is not None:
        add("size_log", *size)
    return checks, ctx


CLOUD_MAIN = ("cloud mode: a cloud session does not commit or push main; switch to a session branch "
              "(claude/...), push it, and the Mac merges it into main")


def remote_head(root, remote, branch):
    r = git(root, "ls-remote", remote, f"refs/heads/{branch}", timeout=120)
    return (r.stdout.split() or [None])[0]


def cmd_check(root, cfg, a):
    checks, ctx = precheck(root, cfg, a.expect_head, a.only)
    ok = all(c["ok"] for c in checks)
    return out({"ok": ok, "mode": "check", "git_mode": ctx["git_mode"], "checks": checks,
                "branch": ctx["branch"], "paths": [f"{xy} {p}" for xy, p in ctx["changes"]]},
               0 if ok else 1)


def cmd_hold(root, cfg, a):
    def write(_waited_s):
        held = hold_reason(root, cfg)
        if held:  # another session's hold is never shortened
            return out({"ok": False, "mode": "hold", "refused": held}, 1)
        until = now_local(cfg) + dt.timedelta(minutes=a.minutes)
        path = runtime_path(root, HOLD_FILE)
        atomic_write(path, json.dumps({"until": iso(until), "why": a.why}, ensure_ascii=False) + "\n", mode=0o600)
        return out({"ok": True, "mode": "hold", "until": iso(until), "why": a.why})
    return with_git_lock(root, "hold", write)  # never starts in the middle of a push


def cmd_release(root, cfg, a):
    path = runtime_path(root, HOLD_FILE)
    was = os.path.lexists(path)
    path.unlink(missing_ok=True)
    return out({"ok": True, "mode": "release", "was_held": was})


def cmd_run(root, cfg, a):
    return with_git_lock(root, "run", lambda waited_s: _run(root, cfg, a, waited_s))


def with_git_lock(root, mode, work):
    """One pusher at a time: the `git` lock (migration 0017). A push held by a parallel
    session is waited for, up to LOCK_WAIT_S, then refused naming the holder (2026-11-22)."""
    base, owner, start = lock.locks_dir(root), f"brain_push-{os.getpid()}", time.monotonic()
    while True:
        try:  # only taking the lock is retried: work never runs twice
            info = lock.acquire(base, "git", owner, pid_bound=True)
            break
        except lock.LockHeld as exc:
            waited = time.monotonic() - start
            if waited >= LOCK_WAIT_S:
                return out({"ok": False, "mode": mode, "refused": "another commit/push is running",
                            "held": exc.info, "waited_s": round(waited, 1)}, 1)
            time.sleep(min(LOCK_POLL_S, max(LOCK_WAIT_S - waited, 0)))
    try:
        return work(round(time.monotonic() - start, 1))
    finally:
        lock.release(base, "git", info["owner"])


LOG_RE = re.compile(r"^## Log[ \t\r]*(?:\n|\Z)", re.M)


class LogEntry:
    """The --log lines: written into today's page before the pre-checks, taken back by `undo`."""

    def __init__(self, root, cfg, lines):
        self.page = journal_path(root, cfg, now_local(cfg).date())
        self.rel = os.path.relpath(self.page, root)
        status = journal_status(self.page)
        if status != "open":
            raise PushError(f"log: today's page {self.rel} is {status or 'missing'}, not open: nothing written")
        self.before = self.after = self.read()
        head = LOG_RE.search(self.before)
        if not head:
            raise PushError(f"log: no `## Log` heading in {self.rel}: nothing written")
        following = re.compile(r"^## ", re.M).search(self.before, head.end())
        end = following.start() if following else len(self.before)
        section = self.before[head.end():end].rstrip()
        self.block = "".join(f"- {line}\n" for line in lines)
        if not f"\n{section}\n".endswith(f"\n{self.block}"):
            top = self.before[:head.end()]
            self.above = top + ("" if top.endswith("\n") else "\n") + section + "\n"
            self.after = self.above + self.block + ("\n" if following else "") + self.before[end:]
            self.write(self.after)

    def read(self):
        return self.page.read_bytes().decode("utf-8")  # line ends kept as they are

    def write(self, text):
        atomic_write(self.page, text, mode=self.page.stat().st_mode & 0o777)

    def undo(self, root):
        """Take our lines back; the problem in words when another session's edit leaves no safe way."""
        if self.after == self.before:
            return None
        try:
            now = self.read()
            if now == self.after:
                self.write(self.before)
            elif now.startswith(self.above + self.block):  # another session added below our lines
                self.write(self.above + now[len(self.above + self.block):])
            elif now != self.before:
                return f"log: {self.rel} changed meanwhile, check that it does not hold the --log line"
            git(root, "--literal-pathspecs", "reset", "-q", "--", self.rel, check=False)
        except (BrainError, OSError, UnicodeDecodeError, subprocess.TimeoutExpired) as exc:
            return f"log: {self.rel} not put back as it was: {exc}"
        return None

    def missing(self, root):
        """The problem in words when HEAD does not hold our lines (the page was rewritten meanwhile)."""
        saved = git(root, "show", f"HEAD:{self.rel}", check=False).stdout.splitlines()
        wanted = self.after.splitlines()
        if all(saved.count(line) >= wanted.count(line) for line in self.block.splitlines()):
            return None
        return f"log: the --log line is not in the committed {self.rel}: add it again"


def _run(root, cfg, a, waited_s=0.0):
    if not getattr(a, "log", None):
        return out(*_commit_push(root, cfg, a, waited_s))
    entry, problem = LogEntry(root, cfg, a.log), None
    try:
        if a.only and not under(entry.rel, a.only):
            a.only.append(entry.rel)
        result, code = _commit_push(root, cfg, a, waited_s)
    except (BrainError, PushError, OSError, subprocess.TimeoutExpired) as exc:
        result, code = {"ok": False, "error": str(exc)}, 1
    finally:
        if not a.committed:
            problem = entry.undo(root)
    if a.committed or code == 0:
        problem = problem or entry.missing(root)
    if problem:
        result["ok"], code = False, code or 1
        result["problems"] = [*result.get("problems", []), problem]
    return out(result, code)


def _commit_push(root, cfg, a, waited_s):
    """(result, exit code) of the pre-checks, the commit and the push."""
    checks, ctx = precheck(root, cfg, a.expect_head, a.only)
    result = {"ok": False, "mode": "run", "git_mode": ctx["git_mode"], "checks": checks,
              "commit": None, "pushed": False, "waited_s": waited_s}
    if ctx.get("cloud_main"):
        result["refused"] = CLOUD_MAIN
        return result, 1
    if not all(c["ok"] for c in checks):
        result["problems"] = [f"{c['check']}: {c['detail']}" for c in checks if not c["ok"]]
        return result, 1
    changes, remote, branch = ctx["changes"], ctx["remote"], ctx["branch"]
    if changes:
        if not a.message:
            return {"ok": False, "error": "changes to commit: -m is required"}, 2
        git(root, "--literal-pathspecs", "add", "-A", "--", *(a.only or ["."]))
        staged = [p for p in git(root, "diff", "--cached", "--name-only", "--no-renames", "-z").stdout.split("\0") if p]
        bad = forbidden_reasons(root, staged)
        if bad or set(staged) != {p for _, p in changes}:
            git(root, "reset", "-q")
            result["problems"] = bad or ["staged set differs from the checked set (concurrent change?)"]
            return result, 1
        msg = []
        for m in a.message + ([f"Co-Authored-By: {a.co_author} <noreply@anthropic.com>"] if a.co_author else []):
            msg += ["-m", m]
        git(root, "commit", "-q", *msg)
        a.committed = True
        result["commit"] = git(root, "rev-parse", "--short", "HEAD").stdout.strip()
        result["committed_paths"] = len(staged)
    same = [o for o in a.only if not any(under(p, [o]) for _, p in changes)]
    if same or not changes:
        result["note"] = ("" if changes else "nothing committed: ") + "no change" + (
            f" under {', '.join(same)} (unchanged, ignored by Git, or deleted in an earlier commit)" if same else "")
    if ctx["git_mode"] == "local":
        result["ok"] = True
        return result, 0
    head = git(root, "rev-parse", "HEAD").stdout.strip()
    if remote_head(root, remote, branch) != head:
        last = None
        for _ in range(2):  # the first SSH push after idle has failed once (2026-09-28)
            r = git(root, "push", remote, branch, check=False, timeout=180)
            if r.returncode == 0:
                last = None
                break
            last = " | ".join((r.stdout + r.stderr).strip().splitlines()[:5])
        if last:
            result["problems"] = [f"git push failed: {last}"]
            return result, 1
        result["pushed"] = True
    rh = remote_head(root, remote, branch)
    result["remote_head"] = (rh or "")[:7]
    result["ok"] = rh == head
    if not result["ok"]:
        result["problems"] = [f"remote {remote}/{branch} is {rh}, HEAD is {head}"]
    return result, 0 if result["ok"] else 1


def plain_name(text: str) -> str:
    if not text.strip() or re.search(r"[<>\r\n]", text):
        raise argparse.ArgumentTypeError("a name only, without address or line break")
    return text.strip()


def log_line(text: str) -> str:
    if not text.strip() or len(f"{text}.".splitlines()) != 1:
        raise argparse.ArgumentTypeError("one line of text, not empty")
    return text.strip()


def hold_minutes(text: str) -> int:
    n = int(text)  # not a number: argparse reports the ValueError
    if not 1 <= n <= HOLD_MAX_MIN:
        raise argparse.ArgumentTypeError(f"1 to {HOLD_MAX_MIN} minutes")
    return n


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--root")
    sub = ap.add_subparsers(dest="cmd", required=True)
    c = sub.add_parser("check")
    r = sub.add_parser("run")
    r.add_argument("-m", "--message", action="append", default=[], help="one line each")
    r.add_argument("--co-author", metavar="NAME", type=plain_name,
                   help="Claude models: add the Co-Authored-By line, e.g. 'Claude Sonnet 5.6'")
    r.add_argument("--log", metavar="LINE", action="append", default=[], type=log_line,
                   help="also add this entry to today's journal Log and commit the page (repeatable)")
    r.set_defaults(committed=False)
    for p in (c, r):
        p.add_argument("--expect-head", metavar="SHA",
                       help="refuse unless HEAD starts with SHA (>= 7 chars): the HEAD this session last saw")
        p.add_argument("--only", metavar="PATH", action="append", default=[],
                       help="commit only these paths (repeatable; a directory covers its contents); "
                            "other changes are left to the parallel sessions that own them")
    h = sub.add_parser("hold", help="refuse every commit and push of this brain for a while")
    h.add_argument("--minutes", type=hold_minutes, required=True, metavar="N", help=f"1 to {HOLD_MAX_MIN}")
    h.add_argument("--why", type=log_line, required=True, metavar="TEXT", help="one line, shown to who is refused")
    sub.add_parser("release", help="end the hold now")
    a = ap.parse_args(argv)
    try:
        root = Path(a.root).resolve() if a.root else find_root()
        cfg = load_config(root)
        if a.cmd in ("check", "run"):
            a.only = only_paths(root, a.only)
        return {"check": cmd_check, "run": cmd_run, "hold": cmd_hold, "release": cmd_release}[a.cmd](root, cfg, a)
    except (BrainError, PushError, OSError, UnicodeDecodeError, subprocess.TimeoutExpired) as exc:
        return out({"ok": False, "error": str(exc)}, 1)


if __name__ == "__main__":
    sys.exit(main())
