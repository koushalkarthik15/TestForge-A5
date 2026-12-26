"""Redact configured credentials and secret-looking source lines before persistence."""

import re
from collections.abc import Iterable


def redact(text: str, credentials: Iterable[str] = ()) -> str:
    """Remove exact credentials first, then redact entire credential-assignment lines."""
    for value in sorted(set(credentials) - {""}, key=lambda v: (-len(v), v)):
        text = text.replace(value, "[REDACTED]")
    lines = text.splitlines(keepends=True)
    pattern = re.compile(
        r"(?i)(api[_-]?key|access[_-]?token|password|passwd|client[_-]?secret|authorization)\s*[:=]"
    )
    return "".join(
        "# [REDACTED secret-like line]\n" if pattern.search(line) else line for line in lines
    )


def normalize_evidence(text: str) -> str:
    """Remove disposable path randomness from model-visible failure evidence for exact replay."""
    return re.sub(r"/tmp/testforge-dev-[^/\s'\"]+/(repo|output)", r"<\1>", text)
