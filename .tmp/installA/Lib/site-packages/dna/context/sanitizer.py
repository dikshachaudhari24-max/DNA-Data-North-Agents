"""Redact common credential-shaped values before optional local inference."""

import re

_SECRET = re.compile(
    r"(?i)(\b(?:password|passwd|token|secret|api[_-]?key|client[_-]?secret)\b\s*[:=]\s*)([^\s,;]+)"
)
_BEARER = re.compile(r"(?i)\bBearer\s+[A-Za-z0-9._~+/=-]+")


def sanitize_text(value: str) -> str:
    return _BEARER.sub("Bearer [REDACTED]", _SECRET.sub(r"\1[REDACTED]", value))
