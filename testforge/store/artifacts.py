"""Local hash-addressed JSON evidence for the Day 1 workflow."""

import hashlib
import json
from pathlib import Path
from typing import Any


def put_json(directory: Path, value: Any) -> str:
    """Store canonical JSON under its SHA-256 digest; return the event evidence reference."""
    content = (json.dumps(value, sort_keys=True, ensure_ascii=False, indent=2) + "\n").encode()
    digest = hashlib.sha256(content).hexdigest()
    directory.mkdir(parents=True, exist_ok=True)
    path = directory / f"{digest}.json"
    if path.exists() and path.read_bytes() != content:
        raise ValueError("Artifact hash collision or corrupted existing artifact")
    path.write_bytes(content)
    return f"artifact:{digest}"
