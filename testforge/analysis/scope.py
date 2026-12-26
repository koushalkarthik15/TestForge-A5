"""Resolve automatic library scope from static declarations and source layout."""

import configparser
import tomllib
from pathlib import Path
from typing import Any


def package_scope(root: Path) -> dict[str, Any]:
    """Describe scope without executing packaging code or guessing import names."""
    roots = None
    basis = "repository fallback"
    pyproject = root / "pyproject.toml"
    if pyproject.is_file() and not pyproject.is_symlink():
        document = tomllib.loads(pyproject.read_text())
        setuptools = document.get("tool", {}).get("setuptools", {})
        packages = setuptools.get("packages", {})
        find = packages.get("find", {}) if isinstance(packages, dict) else {}
        roots = find.get("where")
        if roots is None and setuptools.get("package-dir"):
            directories = setuptools["package-dir"]
            if not isinstance(directories, dict):
                raise ValueError("Package directory mapping must be a table")
            roots = list(directories.values())
        if roots is None and isinstance(packages, list):
            if not all(isinstance(name, str) for name in packages):
                raise ValueError("Declared packages must contain names")
            roots = [name.replace(".", "/") for name in packages]
        if roots is None and setuptools.get("py-modules"):
            modules = setuptools["py-modules"]
            if not isinstance(modules, list) or not all(isinstance(name, str) for name in modules):
                raise ValueError("Declared modules must contain names")
            roots = [name + ".py" for name in modules]
        if roots is not None:
            basis = "setuptools declaration"
    cfg = root / "setup.cfg"
    if roots is None and cfg.is_file() and not cfg.is_symlink():
        parser = configparser.ConfigParser(interpolation=None)
        parser.read_string(cfg.read_text())
        value = parser.get("options.packages.find", "where", fallback=None)
        if value is not None:
            roots = [line.strip() for line in value.splitlines() if line.strip()]
            basis = "setuptools declaration"
        else:
            packages = parser.get("options", "packages", fallback="")
            if packages.strip() and packages.strip() not in {"find:", "find_namespace:"}:
                roots = [
                    name.strip().replace(".", "/") for name in packages.splitlines() if name.strip()
                ]
                basis = "setuptools declaration"
    if roots is None:
        roots = ["src"] if (root / "src").is_dir() else ["."]
        if roots == ["src"]:
            basis = "src layout"
    if isinstance(roots, str):
        roots = [roots]
    if not isinstance(roots, list) or not roots:
        raise ValueError("Package roots require nonempty relative directories")
    normalized = []
    for name in roots:
        if not isinstance(name, str):
            raise ValueError("Package roots must be relative directories")
        path = Path(name)
        if path.is_absolute() or ".." in path.parts:
            raise ValueError("Package roots must stay inside the repository")
        candidate = root / path
        if (
            not candidate.resolve().is_relative_to(root.resolve())
            or candidate.is_symlink()
            or not (candidate.is_dir() or candidate.suffix == ".py" and candidate.is_file())
        ):
            raise ValueError("Declared package root is unavailable")
        normalized.append(path.as_posix())
    return {"roots": sorted(set(normalized)), "basis": basis}
