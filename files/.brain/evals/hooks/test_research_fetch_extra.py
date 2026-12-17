"""Extra mutation-killing tests for research_fetch (Exa backup key, spend log)."""
from __future__ import annotations

import contextlib
import io
import json
import os
import stat
import sys
import tempfile
import unittest
import urllib.error
from pathlib import Path
from unittest import mock

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parents[2] / ".claude" / "skills" / "deep-study" / "scripts"))

import research_fetch as rf  # noqa: E402

ONE, TWO = "exa-first-1111", "exa-second-2222"
PAID = {"results": [{"url": "https://x.example", "title": "café", "text": "body"}],
        "costDollars": {"total": 0.007}}
LOG = ".brain/runtime.nosync/research/exa-spend.jsonl"


class FakeResp(io.BytesIO):
    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False


def call(argv, env, answers, root):
    bodies = []

    def opener(req, *, timeout):
        bodies.append(json.loads(req.data.decode("utf-8")))
        a = answers[len(bodies) - 1]
        if isinstance(a, tuple):
            raise urllib.error.HTTPError(req.full_url, a[0], "x", {}, io.BytesIO(a[1]))
        return FakeResp(json.dumps(a).encode("utf-8"))
    buf = io.StringIO()
    with mock.patch.object(rf, "ROOT", root), contextlib.redirect_stdout(buf):
        code = rf.run(list(argv), env=env, opener=opener)
    return code, json.loads(buf.getvalue()), bodies, buf.getvalue()


class TestExaSpendLogExtra(unittest.TestCase):
    def test_successful_log_is_reported_private_and_appended(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            for _ in range(2):
                code, out, _, _ = call(("search", "q", "--provider", "exa"), {"EXA_API_KEY": ONE}, [PAID], root)
                self.assertEqual(code, 0)
                self.assertIs(out["spend_logged"], True)
            log = root / LOG
            self.assertEqual(len(log.read_text("utf-8").splitlines()), 2)
            self.assertEqual(stat.S_IMODE(log.stat().st_mode), 0o600)

    def test_a_hard_linked_or_symlinked_log_is_refused(self):
        for kind in ("hard", "sym"):
            with tempfile.TemporaryDirectory() as tmp:
                root = Path(tmp)
                other = root / "other.txt"
                other.write_text("keep\n", encoding="utf-8")
                log = root / LOG
                log.parent.mkdir(parents=True)
                (os.link if kind == "hard" else os.symlink)(other, log)
                code, out, _, _ = call(("search", "q", "--provider", "exa"), {"EXA_API_KEY": ONE}, [PAID], root)
                self.assertEqual(code, 0)
                self.assertIs(out["spend_logged"], False, kind)
                self.assertEqual(other.read_text("utf-8"), "keep\n", kind)

    def test_scrape_asks_exa_for_the_page_text(self):
        with tempfile.TemporaryDirectory() as tmp:
            _, _, bodies, _ = call(("scrape", "https://a.example/p", "--provider", "exa"),
                                   {"EXA_API_KEY": ONE}, [PAID], Path(tmp))
        self.assertEqual(bodies, [{"urls": ["https://a.example/p"], "text": True}])

    def test_output_is_pretty_json_with_readable_non_ascii(self):
        with tempfile.TemporaryDirectory() as tmp:
            _, _, _, raw = call(("search", "q", "--provider", "exa"), {"EXA_API_KEY": ONE}, [PAID], Path(tmp))
        self.assertIn("café", raw)
        self.assertIn('\n  "tool"', raw)

    def test_http_error_is_not_ok_with_or_without_a_tag(self):
        for body in (b'{"tag": "NO_MORE_CREDITS"}', b"not json", b"[]"):
            with tempfile.TemporaryDirectory() as tmp:
                code, out, _, _ = call(("search", "q", "--provider", "exa"), {"EXA_API_KEY": ONE},
                                       [(402, body)], Path(tmp))
            self.assertEqual((code, out["ok"]), (1, False), body)
            self.assertEqual(out["error"], "HTTP 402 from api.exa.ai"
                             + (" (NO_MORE_CREDITS)" if b"NO_MORE" in body else ""))


if __name__ == "__main__":
    unittest.main()
