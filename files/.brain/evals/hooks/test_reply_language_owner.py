"""Extra tests for reply_language.owner_writes_english (Pangea 0.3.74, L7)."""
from __future__ import annotations

import sys
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parents[2] / ".claude" / "hooks" / "_lib"))

import reply_language as rl  # noqa: E402


def user(text):
    return {"type": "user", "message": {"role": "user", "content": text}}


class OwnerWritesEnglishTests(unittest.TestCase):
    def test_english_italian_and_no_telling_word(self):
        self.assertIs(rl.owner_writes_english([user("the file is here and it is not that")]), True)
        self.assertIs(rl.owner_writes_english([user("il file non è qui e che per")]), False)
        self.assertIs(rl.owner_writes_english([user("ok")]), False)
        self.assertIs(rl.owner_writes_english([]), False)

    def test_a_message_without_a_telling_word_leaves_it_to_the_one_before(self):
        self.assertIs(rl.owner_writes_english([user("the file is here and not that"), user("ok")]), True)
        self.assertIs(rl.owner_writes_english([user("il file non è qui che per"), user("ok")]), False)

    def test_only_the_last_telling_message_counts(self):
        self.assertIs(rl.owner_writes_english([user("il file non è qui che per"), user("the file is here and not")]), True)
        self.assertIs(rl.owner_writes_english([user("the file is here and not"), user("il file non è qui che per")]), False)

    def test_prompt_words_alone_show_english(self):
        self.assertIs(rl.owner_writes_english([user("please")]), True)
        self.assertIs(rl.owner_writes_english([user("the")]), True)

    def test_english_must_be_more_than_twice_the_italian_words(self):
        self.assertIs(rl.owner_writes_english([user("the and il")]), False)  # 2 against 1: not more than twice
        self.assertIs(rl.owner_writes_english([user("the and of il")]), True)  # 3 against 1
        self.assertIs(rl.owner_writes_english([user("the and of il che")]), False)  # 3 against 2

    def test_a_list_content_keeps_only_text_blocks(self):
        content = [{"type": "image", "source": {}}, {"type": "text", "text": "the file is here and not"}]
        self.assertIs(rl.owner_writes_english([{"type": "user", "message": {"content": content}}]), True)


if __name__ == "__main__":
    unittest.main()
