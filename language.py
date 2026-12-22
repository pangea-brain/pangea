"""Which language a new brain talks to its owner in (0.3.74, L3-L5).

`detect` returns (code, rule), the first rule that answers: the flag, the owner's own files, the system
locale, then English. Runs on this machine only; nothing is sent anywhere. Not for what an existing brain
speaks: its config says that (migrate.py, pangea_update.py).
"""
from __future__ import annotations

import os
import re
from pathlib import Path

CODE_RE = re.compile(r"[a-z]{2}")
DEFAULT = "en"
MAX_FILES, MAX_BYTES = 200, 2_000_000
MIN_HITS = 20  # stopwords of the winner: under it the text is too short to judge
MARGIN = 1.5  # the winner's words against the second's
SKIP_DIRS = {"node_modules", "venv", "site-packages", "__pycache__"}
FRONT_RE = re.compile(r"\A---\n.*?\n---\n", re.S)
NOT_PROSE_RE = re.compile(r"```.*?(?:```|\Z)|~~~.*?(?:~~~|\Z)|`[^`\n]*`|https?://\S+", re.S)
WORD_RE = re.compile(r"[^\W\d_]+")
# Frequent words; one shared by two languages counts for both, so it never decides.
STOPWORDS = {code: frozenset(words.split()) for code, words in {
    "en": "the and of to is that it for with this are be not have from was but they you which will would there "
          "their what about when",
    "it": "il lo gli di che è non per un una sono con del della ho anche se ma come nel alla questo questa dei "
          "delle più perché",
    "fr": "le les des est et que qui dans pour pas une sur avec sont nous vous mais du au aux ce cette être plus "
          "par je",
    "es": "el los las de que y en un una es no por con para se del como más pero su al lo este esta está muy",
    "de": "der die das und ist nicht ein eine zu mit den von für auf dem sich auch im wird sind ich wir aber oder "
          "wenn",
    "pt": "o os as de que e em um uma é não por com para se do da no na mais mas como ao seu sua são está",
}.items()}


def valid(code) -> bool:
    return isinstance(code, str) and CODE_RE.fullmatch(code) is not None


def texts(folder: Path):
    """The prose of the folder's .md and .txt files, within the caps; hidden, linked and package folders left out."""
    files = read = 0
    for base, dirs, names in os.walk(folder, onerror=lambda _: None):
        dirs[:] = sorted(d for d in dirs if not d.startswith(".") and d not in SKIP_DIRS)
        for name in sorted(names):
            path = Path(base) / name
            if name.startswith(".") or path.suffix.lower() not in (".md", ".txt") or path.is_symlink():
                continue
            if files >= MAX_FILES or read >= MAX_BYTES:
                return
            try:
                if not path.is_file():
                    continue
                with path.open("rb") as f:
                    data = f.read(MAX_BYTES - read)
            except OSError:
                continue
            files, read = files + 1, read + len(data)
            text = data.decode("utf-8", errors="ignore").replace("\r\n", "\n")
            yield NOT_PROSE_RE.sub(" ", FRONT_RE.sub("", text))


def from_files(folder) -> str | None:
    """The language most of the folder's prose is in, or None when there is too little or no clear winner.
    Each paragraph goes to one language and counts by its length: stopwords are denser in some languages."""
    hits, size = dict.fromkeys(STOPWORDS, 0), dict.fromkeys(STOPWORDS, 0)
    for text in texts(Path(folder)):
        for paragraph in re.split(r"\n\s*\n", text.lower()):
            words = WORD_RE.findall(paragraph)
            here = {code: sum(w in stop for w in words) for code, stop in STOPWORDS.items()}
            (best, top), (_, second) = sorted(here.items(), key=lambda kv: -kv[1])[:2]
            if top > second:
                hits[best] += top
                size[best] += len(words)
    (best, top), (_, second) = sorted(size.items(), key=lambda kv: -kv[1])[:2]
    return best if hits[best] >= MIN_HITS and top >= MARGIN * second else None


def from_locale(env) -> str | None:
    """The first locale variable that is set decides, as the system itself reads them."""
    for key in ("LC_ALL", "LC_MESSAGES", "LANG"):
        value = env.get(key)
        if value:
            code = re.split(r"[_.@-]", value)[0].lower()
            return code if valid(code) else None
    return None


def detect(flag=None, source=None, env=None) -> tuple[str, str]:
    if flag is not None:
        if not valid(flag):
            raise ValueError(f"language {flag!r}: give a two-letter lowercase code, such as en, it or fr")
        return flag, "flag"
    found = from_files(source) if source is not None else None
    if found:
        return found, "files"
    found = from_locale(os.environ if env is None else env)
    return (found, "locale") if found else (DEFAULT, "default")
