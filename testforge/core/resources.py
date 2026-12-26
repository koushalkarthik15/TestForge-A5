"""Resolve maintained execution resources in a checkout or installed wheel."""

from pathlib import Path


def resource_path(name: str) -> Path:
    """Use checkout resources when present, otherwise the build-time bundled copy."""
    relative = Path(name)
    if relative.is_absolute() or ".." in relative.parts:
        raise ValueError("Installation resources require relative paths")
    package = Path(__file__).resolve().parents[1]
    for root in (package.parent, package / "_resources"):
        path = root / relative
        if path.exists():
            return path
    raise RuntimeError(
        "Required TestForge resource is missing. Reinstall a complete TestForge wheel."
    )
