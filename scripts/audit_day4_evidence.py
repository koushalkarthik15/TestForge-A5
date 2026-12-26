"""Index retained evidence and detect configured credentials without printing values."""

import argparse
import hashlib
import json
from pathlib import Path


def inspect_file(path: Path, credentials: list[bytes]) -> tuple[str, bool]:
    digest = hashlib.sha256()
    overlap = max((len(value) for value in credentials), default=1) - 1
    tail = b""
    matched = False
    with path.open("rb") as stream:
        while chunk := stream.read(262144):
            digest.update(chunk)
            combined = tail + chunk
            matched |= any(value in combined for value in credentials)
            tail = combined[-overlap:] if overlap else b""
    return digest.hexdigest(), matched


def main() -> None:
    from testforge.gen.llm.provider import load_credentials

    parser = argparse.ArgumentParser()
    parser.add_argument("roots", nargs="+", type=Path)
    parser.add_argument("--output", required=True, type=Path)
    args = parser.parse_args()
    root = Path.cwd().resolve()
    output = args.output.resolve()
    credentials = [value.encode() for value in load_credentials().values() if value]
    files: set[Path] = set()
    for source in args.roots:
        source = source.resolve()
        if not source.is_relative_to(root) or not source.exists():
            raise ValueError("Evidence roots must exist inside the project")
        files.update(source.rglob("*") if source.is_dir() else [source])
    entries, matches = [], []
    for path in sorted(files):
        if path.is_symlink() or not path.is_file() or path.resolve() == output:
            continue
        if not path.resolve().is_relative_to(root):
            raise ValueError("Evidence path escaped project")
        checksum, matched = inspect_file(path, credentials)
        relative = path.relative_to(root).as_posix()
        entries.append({"path": relative, "sha256": checksum, "bytes": path.stat().st_size})
        if matched:
            matches.append(relative)
    report = {
        "schema_v": 1,
        "scope": "retained Day 4 evidence; configured literal values only",
        "files": entries,
        "credential_values_checked": len(credentials),
        "credential_matches": matches,
    }
    output.write_text(json.dumps(report, indent=2) + "\n")
    print(f"Indexed {len(entries)} files; credential matches: {len(matches)}")
    if matches:
        raise SystemExit(1)


if __name__ == "__main__":
    main()
