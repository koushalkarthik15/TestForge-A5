"""Prepare a reproducible evaluation copy; never rewrite upstream source or tests."""

import hashlib
import shutil
import zipfile
from pathlib import Path, PurePosixPath
from typing import Any

from testforge.exec.sandbox import snapshot


def prepare_humanize(
    original: Path, destination: Path, wheel: Path, expected_sha256: str
) -> dict[str, Any]:
    """Add only missing version/catalog build products from a hash-pinned release wheel."""
    if hashlib.sha256(wheel.read_bytes()).hexdigest() != expected_sha256:
        raise ValueError("Distribution hash mismatch")
    if destination.resolve().is_relative_to(original.resolve()):
        raise ValueError("Prepared copy must be outside the upstream target")
    protected = snapshot(original)
    destination.mkdir(parents=True, exist_ok=False)
    for relative in protected:
        copied_path = destination / relative
        copied_path.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(original / relative, copied_path)
    # This is the separately fetched public evaluation fixture, never TestForge's git.
    if (original / ".git").is_dir() and not (original / ".git").is_symlink():
        shutil.copytree(original / ".git", destination / ".git")
    products = {}
    with zipfile.ZipFile(wheel) as archive:
        for entry in archive.infolist():
            path = PurePosixPath(entry.filename)
            if ".." in path.parts or path.is_absolute() or entry.is_dir():
                continue
            permitted = path.as_posix() == "humanize/_version.py" or (
                path.parts[:2] == ("humanize", "locale") and path.suffix == ".mo"
            )
            if not permitted:
                continue
            output = destination / "src" / path
            if output.exists():
                raise ValueError("Build product would replace an upstream file")
            content = archive.read(entry)
            output.parent.mkdir(parents=True, exist_ok=True)
            output.write_bytes(content)
            products[str(output.relative_to(destination))] = hashlib.sha256(content).hexdigest()
    unchanged = snapshot(original) == protected
    copied = snapshot(destination)
    if not unchanged or any(copied.get(path) != digest for path, digest in protected.items()):
        raise ValueError("Original target files changed during preparation")
    return {
        "schema_v": 1,
        "distribution_sha256": expected_sha256,
        "original_unchanged": unchanged,
        "original_files": protected,
        "build_products": products,
    }
