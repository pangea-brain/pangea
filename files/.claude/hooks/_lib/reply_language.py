"""Reply-language check for the Stop hook (journal-checkpoint.py).

Off unless `.brain/config.md` sets `"conversation_language"` (only "it" is known today). It
reads this turn's visible assistant text from the transcript (every text block after the
last real user prompt, so narration lines between tool calls count too), drops code, inline
code, URLs and paths, and flags a block written in English by a stopword count. The hook
then blocks once (stop_hook_active stops any loop) and asks for the text again in the
conversation language. It stays silent when the owner's own last message is in English. Why: {{OWNER}}'s third English slip, 2026-11-06; the memory
`feedback-italian-in-long-sessions` set "a third occurrence means a mechanical check".
Never raises: any problem reading the transcript means no check.
"""
from __future__ import annotations

import json
import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from hook_text import LAST_MESSAGE  # noqa: E402

EN = frozenset("""the and is are to of this that with for not it i i'll i'm you will have be was
from then now when what which there here done waiting first next before after its it's""".split())
IT = frozenset("""il lo la che di e è non per un una sono con del della ho ora poi anche se ma come
gli le nel alla già questo questa quando da dei delle al si mi ti più sto fatto ancora""".split())
PROMPT_EN = frozenset("please can could would should my your how why yes thanks".split())  # a prompt is short

# Save at once (auto_file.check_turn, migration 0088): replies that claim a note or a save.
# "Noted", "I'll remember": needs something a later session loads or finds.
REMEMBER = re.compile(
    r"(?:^|[.!?:;,)\n]\s*|[—–-]\s+|\b(?:ok|okay|perfect|great|done|got it|thanks|perfetto|bene|fatto|va bene)\W+)"
    r"(?:duly |all )?noted\b(?=\s*(?:[.!,:;—–\n-]|$))"
    r"|\bI(?:['’]ve| have)(?: \w+ly| also| now| just)* (?:noted|memori[sz]ed|remembered|taken note|made (?:a )?note"
    r"|made a (?:\w+ )?note|jotted)\b"
    r"|\bI (?:noted|made a note|took note)\b"
    r"|\b(?:I['’]ll|I will)(?: \w+ly| also| now)* (?:remember|keep (?:it|this|that|these|those|\w+ \w+)? ?in mind"
    r"|bear (?:it|this|that) in mind|make a note|take note|note (?:it|this|that)|not forget)\b"
    r"|\b(?:I['’]m|I am) (?:noting|making a note)\b"
    r"|\bho (?:già |anche |appena |ora )*(?:preso nota|annotato|memorizzato|segnato|appuntato|preso (?:un )?appunto)\b"
    r"|\b(?:lo|la|li|le|me lo|me la|me ne|ne|me li|me le)? ?(?:ricorderò|terrò (?:a mente|presente|conto)"
    r"|segnerò|annoterò)\b"
    r"|\b(?:me l[oa]|me li|me le) (?:segno|appunto|annoto|ricordo|ricorderò|sono segnat[oai])\b"
    r"|\bprendo nota\b"
    r"|(?:^|[.!?:;\n]\s*|\b(?:ok|perfetto|bene|fatto|va bene)\W+)(?:preso nota|annotat[oa]|segnat[oa]|memorizzat[oa])"
    r"(?=\s*(?:[.!,:;—–\n-]|$))", re.I)
# "Saved": any file written in the turn can be what is meant.
SAVED = re.compile(
    r"(?:^|[.!?:;,\n]\s*|[—–-]\s+|\b(?:ok|okay|perfect|great|done|got it)\W+)(?:saved|recorded|logged)\b"
    r"(?=\s*(?:[.!,:;—–\n-]|$|to\b|in\b|it\b|that\b|this\b))"
    r"|\bI(?:['’]ve| have)(?: \w+ly| also| now| just)* (?:saved|recorded|stored|logged|written (?:it|this|that) down"
    r"|added (?:it|this|that) to)\b"
    r"|\bI (?:saved|recorded|stored|logged)\b"
    r"|\b(?:is|are|it['’]s|that['’]s|has been|have been)(?: now| also)? (?:noted|saved|recorded|stored|logged)\b"
    r"|\bho (?:già |anche |appena |ora )*(?:salvato|registrato|archiviato|messo in memoria)\b"
    r"|\b(?:l['’]ho|li ho|le ho)(?: \w+)? (?:annotat|segnat|salvat|registrat|memorizzat|appuntat|archiviat)[oaie]\b"
    r"|\b(?:è|sono) (?:stat[oaie] )?(?:già |ora )?(?:salvat|registrat|annotat|memorizzat)[oaie]\b"
    r"|(?:^|[.!?:;\n]\s*|\b(?:ok|perfetto|bene|fatto|va bene)\W+)(?:salvat|registrat)[oa](?=\s*(?:[.!,:;—–\n-]|$))",
    re.I)
# A last message that only announces the answer ("I'm now writing up the summary"), traced eval of 2026-12-22.
ANNOUNCED = re.compile(
    r"\bI(?:['’]m| am)(?: now| just| only| currently)* (?:(?:writing|wrapping) (?:it |this )?up\b"
    r"|writing (?:the|my|your) (?:final )?(?:answer|reply|summary|result|report|recap)\b)"
    r"|(?:^|[.!;:\n]\s*)(?:now )?writing up (?:the|my|your)\b"
    r"|\ball that['’]s left is to (?:report|write|summari[sz]e)\b"
    r"|\b(?:ora|adesso) (?:scrivo|preparo) (?:il|la) (?:riepilogo|risposta|resoconto|riassunto)\b"
    r"|\bsto (?:ora |adesso )?(?:scrivendo|preparando) (?:il|la) (?:riepilogo|risposta|resoconto|riassunto)\b", re.I)
ANNOUNCED_MAX = 300  # characters; a longer message holds the answer too
NAMES = {"it": "Italian"}
TAGGED_RE = re.compile(r"<([a-z][\w-]*)\b[^>]*>.*?(?:</\1\b[^>]*>|\Z)", re.S | re.I)
HARNESS_RE = re.compile(r"\s*(?:\[|Stop hook feedback|This session is being continued|Caveat:)")
MIN_HITS = 3
TAIL_BYTES = 400_000
CODE_RE = re.compile(r"```.*?```", re.S)
INLINE_RE = re.compile(r"`[^`\n]*`")
URL_RE = re.compile(r"\(?https?://\S+\)?")
WORD_RE = re.compile(r"[a-zà-ÿ']+")


def _plain(text: str) -> str:
    text = CODE_RE.sub(" ", text)
    text = INLINE_RE.sub(" ", text)
    text = URL_RE.sub(" ", text)
    return text


def english_blocks(blocks: list[str]) -> list[str]:
    out = []
    for b in blocks:
        words = WORD_RE.findall(_plain(b).lower().replace("’", "'"))
        en = sum(w in EN for w in words)
        it = sum(w in IT for w in words)
        if en >= MIN_HITS and en > 2 * it:
            out.append(b)
    return out


def _is_prompt(entry: dict) -> bool:
    if entry.get("type") != "user":
        return False
    c = (entry.get("message") or {}).get("content")
    if isinstance(c, str):
        return True
    return isinstance(c, list) and not any(isinstance(x, dict) and x.get("type") == "tool_result" for x in c)


def _entries(transcript: Path) -> list[dict]:
    with transcript.open("rb") as f:
        f.seek(0, 2)
        size = f.tell()
        f.seek(max(0, size - TAIL_BYTES))
        raw = f.read().decode("utf-8", errors="replace")
    out = []
    for line in raw.splitlines():
        try:
            e = json.loads(line)
        except ValueError:
            continue
        if isinstance(e, dict):
            out.append(e)
    return out


def turn_texts(entries: list[dict]) -> list[str]:
    texts: list[str] = []
    for e in entries:
        if _is_prompt(e):
            texts = []
        elif e.get("type") == "assistant":
            for x in (e.get("message") or {}).get("content") or []:
                if isinstance(x, dict) and x.get("type") == "text" and isinstance(x.get("text"), str):
                    texts.append(x["text"])
    return texts


def owner_writes_english(entries: list[dict]) -> bool:
    """The owner's last message that shows a language is in English, so an English reply is right (0.3.74, L7).
    What the owner did not type (hook feedback, summaries, notifications, pasted or tagged blocks) is left out;
    a message with no telling word ("ok") leaves the decision to the one before."""
    for e in reversed(entries):
        if not _is_prompt(e) or e.get("isMeta") or e.get("isCompactSummary"):
            continue
        c = (e.get("message") or {}).get("content")
        text = c if isinstance(c, str) else "\n".join(
            x["text"] for x in c if isinstance(x, dict) and isinstance(x.get("text"), str))
        text = TAGGED_RE.sub(" ", text)
        if HARNESS_RE.match(text):
            continue
        words = WORD_RE.findall(_plain(text).lower().replace("’", "'"))
        en = sum(w in EN or w in PROMPT_EN for w in words)
        it = sum(w in IT for w in words)
        if en or it:
            return en > 2 * it
    return False


def check(event: dict, cfg: dict) -> str | None:
    """A block reason, or None."""
    lang = cfg.get("conversation_language")
    if lang not in NAMES:
        return None
    tp = event.get("transcript_path")
    if not isinstance(tp, str) or not tp:
        return None
    try:
        entries = _entries(Path(tp))
        bad = english_blocks(turn_texts(entries))
        if bad and owner_writes_english(entries):
            return None
    except (OSError, ValueError):
        return None
    if not bad:
        return None
    quotes = "; ".join("«" + " ".join(b.split())[:120] + "»" for b in bad[:3])
    name = NAMES[lang]
    return (f"[brain reply-language (Stop hook); state data] This turn's visible text to {{OWNER}} "
            f"was in English: {quotes}. Conversation language is {name} (AGENTS.md § 3). Write "
            f"what that text said again, in {name}; code, paths and "
            f"commands stay as they are. Do not redo any tool work.{LAST_MESSAGE}")
