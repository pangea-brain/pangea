"""Observable-secret patterns shared by memory-write-guard and brain_lint.

Pattern-based detection is incomplete by nature: it catches common key formats
and obvious assignments, not every secret. It never prints matched values.
"""
from __future__ import annotations

import re
from typing import Optional

# Left edge of a match: a word boundary, or the escape `\n`, `\r`, `\t` of a JSON string, whose letter
# would otherwise glue to a secret at the start of a line (session-recall review, 2026-12-17).
_EDGE = r"(?:\b|(?<=\\[nrt]))"

SECRET_PATTERNS = [
    ("private-key", re.compile(r"-----BEGIN (?:RSA |EC |DSA |OPENSSH |PGP |ENCRYPTED )?PRIVATE KEY-----")),
    ("aws-access-key", re.compile(_EDGE + r"(?:AKIA|ASIA)[0-9A-Z]{16}\b")),
    ("anthropic-key", re.compile(_EDGE + r"sk-ant-[A-Za-z0-9_\-]{20,}")),
    # Not inside a word or a hyphenated slug (`...23-sk-v1-...`, raw ids); a diff's removed line
    # (`-sk-...` at line start) still matches, so redaction keeps it.
    ("sk-style-key", re.compile(r"(?:(?<!\w-)(?<!\w)|(?<=\\[nrt])|(?<=\\[nrt]-))sk-(?:proj-)?[A-Za-z0-9_\-]{32,}")),
    ("github-token", re.compile(
        _EDGE + r"(?:(?:ghp|gho|ghu|ghs|ghr)_[A-Za-z0-9]{36,}\b|github_pat_[A-Za-z0-9_]{50,})")),
    ("slack-token", re.compile(_EDGE + r"xox[abprs]-[A-Za-z0-9\-]{10,}")),
    ("google-api-key", re.compile(_EDGE + r"AIza[0-9A-Za-z_\-]{35}\b")),
    ("jwt", re.compile(_EDGE + r"eyJ[A-Za-z0-9_\-]{10,}\.[A-Za-z0-9_\-]{10,}\.[A-Za-z0-9_\-]{10,}")),
    # Firecrawl, Tavily, Apify, Jina: tools that read the web for a brain ({{OWNER}}, 2026-12-22). An Exa key
    # is a plain UUID: only its name (`EXA_API_KEY=`, below) tells it.
    ("scraping-key", re.compile(
        _EDGE + r"(?:fc-[A-Za-z0-9]{32,}|tvly-(?=[A-Za-z0-9_\-]*\d)[A-Za-z0-9_\-]{20,}"
        r"|apify_api_[A-Za-z0-9]{30,}|jina_(?=[A-Za-z0-9_\-]*\d)[A-Za-z0-9_\-]{36,})")),
    # `\\*`: the same assignment inside a JSON string, where the quotes are escaped (session-recall review).
    # `(?<=_)`: a service name before it (`EXA_API_KEY=`, `DB_PASSWORD=`); `_BACKUP` may follow a key's name.
    ("secret-assignment", re.compile(
        r"(?i)(?:" + _EDGE + r"|(?<=_))(?:api[_-]?(?:key|token)(?:_[A-Za-z0-9]{1,20})?|secret|passw(?:or)?d|access[_-]?token|auth[_-]?token|client[_-]?secret)"
        r"\b\\*['\"]?\s*[:=]\s*\\*['\"]?(?=[A-Za-z0-9/+_\-]*\d)[A-Za-z0-9/+_\-]{16,}")),
    # Credentials inside a URL (scheme, `://`, user, `:`, password, `@`, host): userinfo holding a `:`.
    # Security review 0.3.64, finding 2 (2026-12-07).
    # Never starts on the letter of a JSON escape: redacting it would break the record's JSON.
    ("url-credentials", re.compile(_EDGE + r"(?!(?<=\\)[nrt])[A-Za-z][A-Za-z0-9+.\-]*://[^\s/:@'\"]*:[^\s/@'\"]+@")),
]

# Text every match of the pattern must hold (any one of them): without it the slow search is skipped.
# Same answers; the commit check spent half its time here (2026-12-22). A pattern not named is always run.
_NEEDS = {
    "private-key": ("PRIVATE KEY",), "aws-access-key": ("AKIA", "ASIA"), "anthropic-key": ("sk-ant-",),
    "sk-style-key": ("sk-",), "github-token": ("ghp_", "gho_", "ghu_", "ghs_", "ghr_", "github_pat_"),
    "slack-token": ("xox",), "google-api-key": ("AIza",), "jwt": ("eyJ",), "url-credentials": ("://",),
    "scraping-key": ("fc-", "tvly-", "apify_api_", "jina_"),
}

SECRET_FILE_RE = re.compile(
    r"(^|/)(\.env(\..*)?|credentials\.json|token\.json|[^/]*\.pem|[^/]*\.key|id_rsa[^/]*)$")


def scan_secrets(text: object) -> Optional[str]:
    """Return the name of the first matching pattern, or None."""
    if not isinstance(text, str) or not text:
        return None
    for name, pat in SECRET_PATTERNS:
        needs = _NEEDS.get(name)
        if (needs is None or any(n in text for n in needs)) and pat.search(text):
            return name
    return None
