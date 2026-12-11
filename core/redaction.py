"""Helpers for scrubbing secrets from strings that may reach logs or HTTP."""

import re

_PATTERNS = [
    re.compile(r"(?i)(password\s*[=:]\s*)(\S+)"),
    re.compile(r"(?i)(db_password\s*[=:]\s*)(\S+)"),
    re.compile(r"(?i)(secret(?:_key)?\s*[=:]\s*)(\S+)"),
    re.compile(r"(?i)(token\s*[=:]\s*)(\S+)"),
    re.compile(r"(?i)(authorization:\s*bearer\s+)(\S+)"),
]


def redact(text: str) -> str:
    if not text:
        return text
    result = text
    for pat in _PATTERNS:
        result = pat.sub(lambda m: m.group(1) + "***REDACTED***", result)
    return result


def safe_error(exc: BaseException, limit: int = 500) -> str:
    msg = f"{type(exc).__name__}: {exc}"
    return redact(msg)[:limit]