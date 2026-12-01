"""Credential redaction for text that may leave the machine.

Command output and fetched text can contain secrets. Before anything reaches
an LLM provider, a log or the dashboard, this module strips terminal control
sequences and masks credential-looking values.
"""

from __future__ import annotations

import re

# ANSI / VT control sequences: CSI, OSC (bel or ST terminated), and
# single-character escape sequences.
_ANSI_CSI = re.compile(r"\x1b\[[0-9;?<>:]*[ -/]*[@-~]")
_ANSI_OSC = re.compile(r"\x1b\][^\x07\x1b]*(?:\x07|\x1b\\)")
_ANSI_OTHER = re.compile(r"\x1b[@-Z\\-_]")
_CTRL = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]")

# Credential-looking patterns → redacted. Order matters: specific patterns
# first, generic blobs last.
_REDACTIONS: list[tuple[re.Pattern[str], str]] = [
    (re.compile(
        r"-----BEGIN [A-Z ]*PRIVATE KEY-----.*?-----END [A-Z ]*PRIVATE KEY-----",
        re.DOTALL,
    ), "…[redacted private key]"),
    (re.compile(r"\bsk-[A-Za-z0-9_-]{8,}\b"), "sk-…[redacted]"),
    (re.compile(r"\beyJ[A-Za-z0-9_-]{16,}\.[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{8,}"), "JWT…[redacted]"),
    (re.compile(r"\bBearer\s+[A-Za-z0-9._~+/=-]{8,}"), "Bearer …[redacted]"),
    (re.compile(
        r"(?i)\b(api[_-]?key|x-api-key|authorization|token|secret|password|passwd|credential)\b(\s*[:=]\s*)(\S{4,})",
        re.IGNORECASE,
    ), r"\1\2***[redacted]"),
    (re.compile(r"\b[A-Za-z0-9+/]{48,}={0,2}\b"), "…[redacted-blob]"),
]

MAX_CHARS = 3000


def clean(raw: str) -> str:
    text = _ANSI_OSC.sub("", raw or "")
    text = _ANSI_CSI.sub("", text)
    text = _ANSI_OTHER.sub("", text)
    text = _CTRL.sub("", text)
    lines = [ln.rstrip() for ln in text.splitlines()]
    # Compress runs of blank lines.
    out: list[str] = []
    blank = 0
    for ln in lines:
        if not ln:
            blank += 1
            if blank <= 1:
                out.append(ln)
        else:
            blank = 0
            out.append(ln)
    return "\n".join(out).strip()


def redact(text: str) -> str:
    out = text or ""
    for pattern, replacement in _REDACTIONS:
        out = pattern.sub(replacement, out)
    return out
