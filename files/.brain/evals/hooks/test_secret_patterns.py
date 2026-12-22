"""Secret patterns: real key shapes match, hyphenated slugs that contain `sk-` do not.

personal-brain diary 2026-11-23 (raw_add ids ending -sk-v1 trip brain_lint): a raw source
id slug such as `...-2026-11-23-sk-v1-...` is a word inside a hyphenated name, not
a key. Synthetic values only.
"""
from __future__ import annotations

import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(ROOT / ".claude" / "hooks" / "_lib"))

from secret_patterns import SECRET_PATTERNS, _NEEDS, scan_secrets  # noqa: E402

BODY = "A1b2C3d4E5f6G7h8I9j0K1l2M3n4O5p6Q7r8"  # 36 synthetic chars


class SkStyleKeyTest(unittest.TestCase):
    def test_key_alone_matches(self):
        self.assertEqual(scan_secrets("sk-" + BODY), "sk-style-key")

    def test_project_key_matches(self):
        self.assertEqual(scan_secrets("sk-" + "proj-" + BODY), "sk-style-key")

    def test_key_after_assignment_quote_or_space_matches(self):
        for prefix in ("OPENAI=", "key: ", '"', "'", "Bearer ", "(", "\n"):
            with self.subTest(prefix=prefix):
                self.assertEqual(scan_secrets(prefix + "sk-" + BODY), "sk-style-key")

    def test_slug_word_after_hyphen_does_not_match(self):
        slug = "src-20261123-user-declaration-2026-11-23-sk-v1-" + "decl-20261123-almanac-answers-x"
        self.assertIsNone(scan_secrets(slug))
        self.assertIsNone(scan_secrets("id: " + slug))
        self.assertIsNone(scan_secrets("raw/x/" + slug + "/SOURCE.meta.md"))

    def test_removed_diff_line_still_matches(self):
        # observations.py redacts with these patterns: a `git diff` removed line must stay redacted
        for text in ("-sk-" + BODY, "context\n-sk-" + BODY, " -sk-" + BODY):
            with self.subTest(text=text[:12]):
                self.assertEqual(scan_secrets(text), "sk-style-key")

    def test_exactly_32_chars_matches(self):
        self.assertEqual(scan_secrets("sk-" + BODY[:32]), "sk-style-key")

    def test_word_char_before_prefix_does_not_match(self):
        for prefix in ("x", "_", "9"):
            with self.subTest(prefix=prefix):
                self.assertIsNone(scan_secrets(prefix + "sk-" + BODY))

    def test_short_body_does_not_match(self):
        self.assertIsNone(scan_secrets("sk-" + BODY[:31]))

    def test_anthropic_key_still_named_first(self):
        self.assertEqual(scan_secrets("sk-" + "ant-" + BODY), "anthropic-key")


class QuickCheckTest(unittest.TestCase):
    """scan_secrets skips a pattern when the text lacks what every match holds: no secret may slip through."""
    SAMPLES = {
        "private-key": ["-----BEGIN " + k + "PRIVATE" + " KEY-----"
                        for k in ("", "RSA ", "EC ", "DSA ", "OPENSSH ", "PGP ", "ENCRYPTED ")],
        "aws-access-key": [k + "ABCDEFGH12345678" for k in ("AK" + "IA", "AS" + "IA")],
        "anthropic-key": ["sk-" + "ant-" + BODY],
        "sk-style-key": ["sk-" + BODY, "sk-" + "proj-" + BODY],
        "github-token": ["gh" + c + "_" + BODY for c in "pousr"] + ["github" + "_pat_" + BODY + BODY],
        "slack-token": ["xo" + "x" + c + "-" + BODY for c in "abprs"],
        "google-api-key": ["AI" + "za" + BODY[:35]],
        "jwt": ["ey" + "J" + BODY + "." + BODY + "." + BODY],
        "secret-assignment": [k + "=" + BODY for k in ("api_key", "API-KEY", "Secret", "passwd", "password",
                                                       "access_token", "auth-token", "CLIENT_SECRET")],
        "scraping-key": [k + BODY for k in ("fc" + "-", "tvly" + "-", "tvly" + "-dev-", "apify" + "_api_", "ji" + "na_")],
        "url-credentials": ["https:" + "//user:pass" + "@host.invalid/x", "x+y:" + "//:p" + "@h"],
    }

    def test_every_form_of_every_pattern_is_still_found(self):
        self.assertEqual(set(self.SAMPLES), {n for n, _ in SECRET_PATTERNS})
        for name, samples in self.SAMPLES.items():
            for sample in samples:
                for text in (sample, "words\n" + sample + "\nwords", '{"a": "x\\n' + sample + '"}'):
                    with self.subTest(pattern=name, sample=sample[:14]):
                        self.assertEqual(scan_secrets(text), name)

    def test_the_quick_check_names_real_patterns(self):
        self.assertLessEqual(set(_NEEDS), {n for n, _ in SECRET_PATTERNS})

    def test_a_key_under_the_service_name_is_found(self):
        """`EXA_API_KEY=...` passed: `_` before `API_KEY` is no word boundary ({{OWNER}}, 2026-12-22)."""
        for name in ("EXA_API" + "_KEY", "EXA_API" + "_KEY_BACKUP", "BRIGHTDATA_API" + "_TOKEN", "MY_CLIENT" + "_SECRET",
                     "DB_PASS" + "WORD", "serp_api" + "_key"):
            for form in (name + "=" + BODY, "export " + name + "='" + BODY + "'", '{"' + name + '": "' + BODY + '"}',
                         name + ": 0a1b2c3d-1111-4222-8333-0a1b2c3d4e5f"):
                with self.subTest(form=form[:30]):
                    self.assertEqual(scan_secrets(form), "secret-assignment")

    def test_names_and_placeholders_are_no_secrets(self):
        for text in ("EXA_API" + "_KEY", "read EXA_API" + "_KEY from the secret store", "EXA_API" + "_KEY=your-key-goes-here-please",
                     'os.environ["EXA_API' + '_KEY"]', "Bearer fc" + "-YOUR-API-KEY", "tvly" + "-YOUR_API_KEY",
                     "the fc" + "-list command", "ji" + "na_embeddings_v3"):
            with self.subTest(text=text):
                self.assertIsNone(scan_secrets(text))


if __name__ == "__main__":
    unittest.main()
