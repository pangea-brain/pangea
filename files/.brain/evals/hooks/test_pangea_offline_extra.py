"""No network defers the update check; a broken release cache never touches the brain's own repository."""
import subprocess
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from test_pangea_update import PangeaBase, GIT_ENV, pu  # noqa: E402


class FetchReleasesOfflineTest(PangeaBase):
    PHRASES = ("Could not resolve host: github.com", "Failed to connect to github.com port 443",
               "Couldn't connect to server", "Connection timed out after 300 ms",
               "Network is unreachable", "Network is down", "Resolving timed out after 5000 ms",
               "ssh: connect to host github.com port 22: Operation timed out",
               "ssh: connect to host github.com port 22: No route to host")

    def setUp(self):
        super().setUp()
        self.release("1.0.0", self.v1)
        self.brain.mkdir(parents=True, exist_ok=True)

    def failing(self, text):
        orig = pu.git

        def fake(cwd, *args, **kw):
            if args[0] in ("fetch", "clone"):
                raise RuntimeError(f"git {args[0]}: fatal: unable to access 'https://x/': {text}")
            return orig(cwd, *args, **kw)
        pu.git = fake
        self.addCleanup(setattr, pu, "git", orig)
        return lambda: setattr(pu, "git", orig)

    def test_first_clone_offline_defers_for_every_phrase(self):
        for text in self.PHRASES:
            with self.subTest(text):
                back = self.failing(text)
                with self.assertRaises(pu.Deferred) as cm:
                    pu.fetch_releases(self.brain, str(self.repo), env=GIT_ENV)
                self.assertIn(text, str(cm.exception))
                back()

    def test_later_fetch_offline_defers_for_every_phrase(self):
        pu.fetch_releases(self.brain, str(self.repo), env=GIT_ENV)  # the cache now exists
        for text in self.PHRASES:
            with self.subTest(text):
                back = self.failing(text)
                with self.assertRaises(pu.Deferred):
                    pu.fetch_releases(self.brain, str(self.repo), env=GIT_ENV)
                back()

    def test_other_git_errors_stay_failures_on_clone_and_fetch(self):
        back = self.failing("The requested URL returned error: 404")
        with self.assertRaises(RuntimeError):
            pu.fetch_releases(self.brain, str(self.repo), env=GIT_ENV)
        back()
        pu.fetch_releases(self.brain, str(self.repo), env=GIT_ENV)
        self.failing("Permission denied (publickey)")
        with self.assertRaises(RuntimeError):
            pu.fetch_releases(self.brain, str(self.repo), env=GIT_ENV)

    def test_a_git_that_never_answers_defers(self):
        orig = pu.git

        def hanging(cwd, *args, **kw):
            if args[0] in ("fetch", "clone"):
                raise subprocess.TimeoutExpired(["git", args[0]], 600)
            return orig(cwd, *args, **kw)
        pu.git = hanging
        self.addCleanup(setattr, pu, "git", orig)
        with self.assertRaises(pu.Deferred):
            pu.fetch_releases(self.brain, str(self.repo), env=GIT_ENV)

    def test_a_broken_cache_is_rebuilt_and_the_brain_keeps_its_tags(self):
        """A clone killed halfway leaves a folder that is no repository: git would walk up to the brain's
        own one and prune its tags, restore points included."""
        def g(*a):
            return subprocess.run(["git", *a], cwd=str(self.brain), env=GIT_ENV, capture_output=True,
                                  text=True, check=True).stdout
        if not (self.brain / ".git").exists():
            g("init", "-q")
        g("commit", "-q", "--allow-empty", "-m", "x")
        g("tag", "pangea-before-1.0.0")
        cache = self.brain / pu.RUNTIME / "repo.git"
        (cache / "objects").mkdir(parents=True)
        repo = pu.fetch_releases(self.brain, str(self.repo), env=GIT_ENV)
        self.assertIn("pangea-before-1.0.0", g("tag", "-l"))
        self.assertNotIn("v1.0.0", g("tag", "-l"))
        self.assertTrue(pu.tag_oid(repo, "v1.0.0", env=GIT_ENV))

    def test_a_good_cache_is_kept(self):
        repo = pu.fetch_releases(self.brain, str(self.repo), env=GIT_ENV)
        (repo / "marker").write_text("same folder", encoding="utf-8")
        pu.fetch_releases(self.brain, str(self.repo), env=GIT_ENV)
        self.assertTrue((repo / "marker").is_file())

    def test_a_failed_first_clone_leaves_no_folder(self):
        with self.assertRaises(RuntimeError):
            pu.fetch_releases(self.brain, str(self.tmp / "missing"), env=GIT_ENV)
        self.assertEqual([p.name for p in (self.brain / pu.RUNTIME).glob("*repo*")], [])


if __name__ == "__main__":
    unittest.main()
