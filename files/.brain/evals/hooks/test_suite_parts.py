"""Tests for the test runner's parts and order (test_run.py) and for the fixture template (test_lints.copy_brain).

A slow test file is split into parts that run at the same time: every test runs exactly once, a failure in any
part fails the file, and the summed counts stay those of the whole file. Run: python3 -m unittest test_suite_parts
"""
from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

SRC = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(SRC / ".claude/skills/brain-lint/scripts"))
sys.path.insert(0, str(Path(__file__).resolve().parent))

sys.path.insert(0, str(SRC / ".claude/skills/daily-journal/scripts"))

import pangea_update  # noqa: E402
import test_lints  # noqa: E402
import test_run  # noqa: E402

SUITE_TEXT = """import unittest
from pathlib import Path

SEEN = Path({seen!r})

class A(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.ready = True

    def note(self):
        self.assertTrue(self.ready)
        with SEEN.open("a") as f:
            f.write(self.id() + "\\n")

    def test_1(self): self.note()
    def test_2(self): self.note()
    def test_3(self): self.note()

class B(A):
    def test_4(self): self.note()
    @unittest.skip("on purpose")
    def test_5(self): self.note()
"""


class PartsCase(unittest.TestCase):
    def setUp(self):
        self.root = Path(tempfile.mkdtemp(prefix="suite parts "))
        self.addCleanup(shutil.rmtree, self.root, True)
        self.suite = self.root / test_run.SUITE
        self.suite.mkdir(parents=True)
        (self.root / ".gitignore").write_text(".brain/runtime.nosync/\n__pycache__/\nseen.txt\n", encoding="utf-8")
        subprocess.run(["git", "init", "-q", str(self.root)], check=True)
        self.seen = self.root / "seen.txt"
        self.w("test_slow.py", SUITE_TEXT.format(seen=str(self.seen)))
        self.w("test_quick.py", "import unittest\nclass Q(unittest.TestCase):\n    def test_q(self): pass\n")

    def w(self, name, text):
        (self.suite / name).write_text(text, encoding="utf-8")

    def times(self, **files):
        p = self.root / test_run.TIMES
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(json.dumps({f"{n}.py": {"seconds": s, "tests": t} for n, (s, t) in files.items()}),
                     encoding="utf-8")

    def log(self, r):
        return Path(r["log"]).read_text(encoding="utf-8")


class TestParts(PartsCase):
    def test_a_slow_file_runs_in_parts_and_every_test_runs_once(self):
        self.times(test_slow=(400, 8), test_quick=(1, 1))
        r = test_run.run(self.root, jobs=3)
        self.assertEqual((r["exit"], r["ran"], r["skipped"], r["ok"]), (0, 9, 1, True), self.log(r))
        seen = self.seen.read_text(encoding="utf-8").split()
        self.assertEqual(len(seen), 7)
        self.assertEqual(len(set(seen)), 7)
        self.assertEqual(self.log(r).count("== test_slow.py: exit 0"), 1)  # one verdict per file
        self.assertIn("-- part 3 of 3: exit 0", self.log(r))
        self.assertIn("== test_quick.py: exit 0", self.log(r))
        self.assertIn("Ran 9 tests in 2 files", self.log(r))

    def test_counts_match_the_unsplit_run(self):
        whole = test_run.run(self.root, jobs=1)
        self.times(test_slow=(400, 8), test_quick=(1, 1))
        split = test_run.run(self.root, jobs=3)
        self.assertEqual((whole["ran"], whole["skipped"]), (split["ran"], split["skipped"]))

    def test_a_failure_in_one_part_fails_the_file_once(self):
        self.w("test_slow.py", SUITE_TEXT.format(seen=str(self.seen)).replace(
            "def test_4(self): self.note()", "def test_4(self): self.fail('planted')"))
        self.times(test_slow=(400, 8), test_quick=(1, 1))
        r = test_run.run(self.root, jobs=3)
        self.assertEqual((r["exit"], r["ok"], r["ran"]), (1, False, 9))
        self.assertTrue(self.log(r).endswith("FAILED: test_slow.py\n"), self.log(r)[-200:])
        self.assertIn("planted", self.log(r))

    def test_a_file_that_cannot_be_imported_fails(self):
        self.w("test_slow.py", "import no_such_module_here\n")
        self.times(test_slow=(400, 8), test_quick=(1, 1))
        r = test_run.run(self.root, jobs=3)
        self.assertFalse(r["ok"])
        self.assertIn("FAILED: test_slow.py", self.log(r))

    def test_a_file_that_shrank_below_its_parts_still_passes(self):
        self.w("test_slow.py", "import unittest\nclass Q(unittest.TestCase):\n    def test_q(self): pass\n")
        self.times(test_slow=(400, 8), test_quick=(1, 1))
        r = test_run.run(self.root, jobs=3)
        self.assertEqual((r["exit"], r["ran"], r["ok"]), (0, 2, True), self.log(r))

    def test_a_file_left_without_tests_fails(self):
        if sys.version_info < (3, 12):
            self.skipTest("unittest reports no tests as a failure only since Python 3.12")
        self.w("test_slow.py", "# none\n")
        self.times(test_slow=(400, 8), test_quick=(1, 1))
        self.assertFalse(test_run.run(self.root, jobs=3)["ok"])

    def test_parts_that_see_different_tests_fail(self):
        """A file whose tests change from one process to the next could lose a test between two parts."""
        self.w("test_slow.py", "import os, unittest\nclass Q(unittest.TestCase): pass\n"
               "n = len(os.listdir(os.path.dirname(__file__) + '/../count'))\n"
               "open(os.path.dirname(__file__) + '/../count/%d' % os.getpid(), 'w').close()\n"
               "for i in range(4 + n):\n    setattr(Q, 'test_%d' % i, lambda self: None)\n")
        (self.suite.parent / "count").mkdir()
        done = [test_run._one(self.root, "test_slow.py", part, 2) for part in (1, 2)]
        self.assertEqual([d[0] for d in done], [0, 0])
        code, log = pangea_update._judged(1, test_run.file_block("test_slow.py", done))
        self.assertEqual((code, pangea_update.FAIL_RE.findall(log)), (1, [("test_slow.py", "exit 1")]))

    def test_a_crashed_part_is_named_even_beside_a_failure(self):
        """The updater compares the names of the failures: a crash must reach it, under the bare file name."""
        crash = "import os, unittest\nclass Q(unittest.TestCase):\n    def test_a(self): self.fail('planted')\n" \
                "    def test_b(self): os._exit(9)\n"
        self.w("test_slow.py", crash)
        self.times(test_slow=(400, 2), test_quick=(1, 1))
        r = test_run.run(self.root, jobs=2)
        code, log = pangea_update._judged(r["exit"], self.log(r))
        names = [n for n, _where in pangea_update.FAIL_RE.findall(log)]
        self.assertEqual((code, sorted(names)), (1, ["test_a", "test_slow.py"]), log)
        self.assertEqual(json.loads((self.root / test_run.TIMES).read_text(encoding="utf-8"))["test_slow.py"],
                         {"seconds": 400, "tests": 2})  # a failed run keeps the last good time


class TestPlan(PartsCase):
    def plan(self, jobs):
        return test_run.plan_units(self.root, jobs, sorted(self.suite.glob("test*.py")))

    def test_without_times_largest_files_first_and_whole(self):
        self.assertEqual(self.plan(4), [("test_slow.py", 1, 1), ("test_quick.py", 1, 1)])

    def test_a_large_file_never_timed_is_split_by_its_tests(self):
        n = 2 * test_run.PART_TESTS + 1
        self.w("test_big.py", "import unittest\nclass Q(unittest.TestCase):\n"
               + "".join(f"    def test_{i}(self): pass\n" for i in range(n)))
        self.assertEqual([u for u in self.plan(8) if u[0] == "test_big.py"], [("test_big.py", p, 3) for p in (1, 2, 3)])
        self.assertEqual(len([u for u in self.plan(2) if u[0] == "test_big.py"]), 2)
        r = test_run.run(self.root, pattern="test_big.py", jobs=8)
        self.assertEqual((r["ran"], r["ok"]), (n, True))

    def test_measured_times_decide_the_order(self):
        self.times(test_slow=(2, 8), test_quick=(9, 1))
        self.assertEqual(self.plan(4), [("test_quick.py", 1, 1), ("test_slow.py", 1, 1)])

    def test_never_more_parts_than_tests_or_jobs(self):
        self.times(test_slow=(4000, 8), test_quick=(1, 1))
        self.assertEqual(len([u for u in self.plan(4) if u[0] == "test_slow.py"]), 4)
        self.assertEqual(len([u for u in self.plan(40) if u[0] == "test_slow.py"]), 8)

    def test_a_file_never_timed_goes_first(self):
        self.times(test_slow=(9, 8))
        self.assertEqual(self.plan(4)[0], ("test_quick.py", 1, 1))

    def test_unreadable_times_are_ignored(self):
        self.times(test_slow=(9, 8))
        for bad in ("not json", "[]", '{"test_slow.py": 3}', '{"test_slow.py": {"seconds": "x", "tests": 1}}'):
            (self.root / test_run.TIMES).write_text(bad, encoding="utf-8")
            self.assertEqual(self.plan(4), [("test_slow.py", 1, 1), ("test_quick.py", 1, 1)], bad)

    def test_a_run_saves_the_times_and_a_partial_run_keeps_the_others(self):
        self.times(test_gone=(5, 5), test_slow=(400, 8))
        test_run.run(self.root, pattern="test_quick.py", jobs=2)
        got = json.loads((self.root / test_run.TIMES).read_text(encoding="utf-8"))
        self.assertEqual(got["test_slow.py"], {"seconds": 400, "tests": 8})
        self.assertEqual(got["test_quick.py"]["tests"], 1)
        self.assertNotIn("test_gone.py", got)


class TestTemplate(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="template "))
        self.addCleanup(shutil.rmtree, self.tmp, True)

    def test_a_copy_from_the_template_equals_a_direct_copy_and_stands_alone(self):
        def tree(d):
            return {p.relative_to(d).as_posix(): (p.stat().st_mode, p.read_bytes()) for p in d.rglob("*") if p.is_file()}
        test_lints._TEMPLATES.clear()  # built now, not minutes ago: another session may write in this brain
        test_lints._copy_brain(SRC, self.tmp / "direct")
        test_lints.copy_brain(SRC, self.tmp / "one")
        self.assertEqual(tree(self.tmp / "one"), tree(self.tmp / "direct"))
        (self.tmp / "one/AGENTS.md").write_text("changed\n", encoding="utf-8")
        shutil.rmtree(self.tmp / "one/.claude")
        test_lints.copy_brain(SRC, self.tmp / "two")
        self.assertEqual(tree(self.tmp / "two"), tree(self.tmp / "direct"))

    def test_clone_tree_without_the_system_call_copies(self):
        (self.tmp / "a/b").mkdir(parents=True)
        (self.tmp / "a/b/f").write_text("x", encoding="utf-8")
        os.symlink("f", self.tmp / "a/b/l")
        real, test_lints._clonefile = test_lints._clonefile, lambda a, b: False
        self.addCleanup(setattr, test_lints, "_clonefile", real)
        test_lints.clone_tree(self.tmp / "a", self.tmp / "c")
        self.assertEqual((self.tmp / "c/b/f").read_text(encoding="utf-8"), "x")
        self.assertTrue((self.tmp / "c/b/l").is_symlink())


if __name__ == "__main__":
    unittest.main()
