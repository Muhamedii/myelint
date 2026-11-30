"""Scrub common secrets out of text before it is stored, so they are never sent to a model.

Pattern-based, so it catches the usual shapes (keys, tokens, passwords, private keys,
credentials in URLs), not every possible secret.
"""
import re

MARK = "[redacted]"
WHOLE = [
    re.compile(r"-----BEGIN [A-Z ]*PRIVATE KEY-----.*?(?:-----END [A-Z ]*PRIVATE KEY-----|\Z)", re.S),
    re.compile(r"\bAKIA[0-9A-Z]{16}\b"),
    re.compile(r"\bgh[pousr]_[A-Za-z0-9]{30,}\b"),
    re.compile(r"\bgithub_pat_[A-Za-z0-9_]{40,}\b"),
    re.compile(r"\bxox[abprs]-[A-Za-z0-9-]{10,}\b"),
    re.compile(r"\bsk[-_](?:live|test|proj|ant)?[-_]?[A-Za-z0-9_-]{20,}\b"),
    re.compile(r"\beyJ[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{8,}\b"),
]
BEARER = re.compile(r"(?i)\b(bearer|basic)\s+[A-Za-z0-9._~+/=-]{16,}")
URL_CREDS = re.compile(r"(?i)\b([a-z][a-z0-9+.-]*://[^\s:/@]+):[^\s@/]+@")
ASSIGN = re.compile(
    r"""(?ix)\b((?:[a-z0-9_.-]*?)(?:password|passwd|pwd|secret|token|api[_-]?key|access[_-]?key|
        private[_-]?key|client[_-]?secret|auth[_-]?key|connection[_-]?string)[a-z0-9_.-]*)
        (["']?\s*[:=]\s*["']?)([^\s"',;<>]{6,})""")


def scrub(text: str):
    """Return (clean_text, number_of_redactions)."""
    if not text:
        return text, 0
    n = 0
    for rx in WHOLE:
        text, k = rx.subn(MARK, text)
        n += k
    text, k = BEARER.subn(lambda m: f"{m.group(1)} {MARK}", text)
    n += k
    text, k = URL_CREDS.subn(lambda m: f"{m.group(1)}:{MARK}@", text)
    n += k

    def assign(m):
        return m.group(0) if m.group(3).startswith(MARK) else f"{m.group(1)}{m.group(2)}{MARK}"
    out = ASSIGN.sub(assign, text)
    n += sum(1 for m in ASSIGN.finditer(text) if not m.group(3).startswith(MARK))
    return out, n
