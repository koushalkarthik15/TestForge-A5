"""New-file-only patch export, preserving model code including its newline convention."""

import difflib
from pathlib import PurePosixPath


def new_file_patch(relative: str, source: str) -> str:
    """Create a valid Git patch for generated/ only; do not normalize source text."""
    path = PurePosixPath(relative)
    if (
        path.is_absolute()
        or ".." in path.parts
        or len(path.parts) < 2
        or path.parts[0] != "generated"
    ):
        raise ValueError("Patch additions must stay under generated/")
    lines = difflib.unified_diff(
        [], source.splitlines(keepends=True), fromfile="/dev/null", tofile="b/" + path.as_posix()
    )
    return "".join(
        line if line.endswith("\n") else line + "\n\\ No newline at end of file\n" for line in lines
    )
