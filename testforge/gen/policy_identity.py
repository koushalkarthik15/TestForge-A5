"""Bind comparisons to the actual generation, execution and selection policy code."""

import hashlib
from pathlib import Path


def generation_policy_hash() -> str:
    root = Path(__file__).resolve().parents[1]
    digest = hashlib.sha256()
    for folder in ("analysis", "core", "exec", "gen", "graph", "mutation"):
        for path in sorted((root / folder).rglob("*.py")):
            digest.update(path.relative_to(root).as_posix().encode())
            digest.update(path.read_bytes())
    return digest.hexdigest()
