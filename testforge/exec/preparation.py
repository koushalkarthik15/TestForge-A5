"""Resolve declared preparation inputs without running setup code or fetching packages."""

import hashlib
import json
import re
from collections import defaultdict
from pathlib import Path
from typing import Any

from packaging.requirements import InvalidRequirement, Requirement
from packaging.utils import canonicalize_name

from testforge.analysis.scanner import permitted_path
from testforge.exec.sandbox import snapshot


def preparation_plan(
    root: Path,
    project: dict[str, Any],
    *,
    extras: list[str] | None = None,
    install_target: bool = False,
    requirement_files: list[str] | None = None,
    toolchain: dict[str, str] | None = None,
) -> dict[str, Any]:
    """Keep requirements, constraints, provenance and blockers independently auditable."""
    root = root.resolve()
    selected = sorted({canonicalize_name(value) for value in extras or []})
    if (set(selected) - project["optional_dependencies"].keys()) and not project.get(
        "metadata_required", False
    ):
        raise ValueError("Unknown test extra selected for dependency preparation")
    selected_files = requirement_files
    if selected_files is None:
        selected_files = ["requirements.txt"] if (root / "requirements.txt").exists() else []
    package = dict(project.get("package", {"enabled": False, "name": None}))
    package["available"] = package["enabled"]
    package["enabled"] = package["enabled"] and install_target
    value: dict[str, Any] = {
        "schema_v": 1,
        "package": package,
        "source_hashes": {},
        "status": "inputs_resolved",
        "selected_extras": selected,
        "selected_requirement_files": selected_files,
        "requirements": [],
        "constraints": [],
        "input_hashes": {},
        "toolchain_constraints": [],
        "blockers": [],
        "resolution": "unavailable: package versions and artifacts have not been acquired",
    }
    if project.get("metadata_identity"):
        value["metadata_identity"] = project["metadata_identity"]
        value["source_hashes"] = snapshot(root)
    rows = [*project["runtime_dependencies"], *project["pytest_dependencies"]]
    if value["package"]["enabled"]:
        value["source_hashes"] = snapshot(root)
        if value["package"]["name"] is None:
            value["blockers"].append("Project package name needs isolated metadata discovery")
        else:
            rows.extend(project["build_dependencies"])
    for extra in selected:
        rows.extend(project["optional_dependencies"].get(extra, []))
    for row in rows:
        if row["direct_reference"]:
            value["blockers"].append("Direct dependency references require acquisition policy")
            continue
        name = row["name"]
        if row["extras"]:
            name += "[" + ",".join(row["extras"]) + "]"
        value["requirements"].append(
            name + row["specifier"] + ("; " + row["marker"] if row["marker"] else "")
        )

    seen: set[tuple[str, bool]] = set()
    active: set[str] = set()

    def visit(reference: str, parent: Path, constraint: bool) -> None:
        candidate = parent / reference
        if Path(reference).is_absolute():
            value["blockers"].append("Requirement includes must stay inside the repository")
            return
        path = candidate.resolve()
        if not path.is_relative_to(root):
            value["blockers"].append("Requirement includes must stay inside the repository")
            return
        # Check lexical ancestors too, so a symlink resolving inside the repo is blocked.
        if any(p.is_symlink() for p in (candidate, *candidate.parents) if p != root):
            value["blockers"].append("Symlinked requirement inputs are unsupported")
            return
        relative = path.relative_to(root).as_posix()
        if not permitted_path(path.relative_to(root)):
            value["blockers"].append("Requirement inputs must follow the source privacy policy")
            return
        if relative in active:
            value["blockers"].append("Requirement include cycle detected")
            return
        if (relative, constraint) in seen:
            return
        try:
            content = path.read_bytes()
            text = content.decode("utf-8")
        except (OSError, UnicodeError):
            value["blockers"].append("Requirement input is missing or unreadable")
            return
        value["input_hashes"][relative] = hashlib.sha256(content).hexdigest()
        seen.add((relative, constraint))
        active.add(relative)
        for line in text.splitlines():
            line = line.split(" #", 1)[0].strip()
            if not line or line.startswith("#"):
                continue
            include = re.fullmatch(r"(?:-r\s*|--requirement(?:=|\s+))(.+)", line)
            limit = re.fullmatch(r"(?:-c\s*|--constraint(?:=|\s+))(.+)", line)
            if include or limit:
                match = include or limit
                assert match is not None
                visit(match[1].strip().strip("\"'"), path.parent, constraint or limit is not None)
                continue
            if line.startswith("-") or line.endswith("\\"):
                value["blockers"].append(
                    "Unsupported pip option or continuation needs preparation support"
                )
                continue
            try:
                requirement = Requirement(line.split(" #", 1)[0].strip())
            except InvalidRequirement:
                value["blockers"].append("Invalid requirement declaration")
                continue
            if requirement.url:
                value["blockers"].append("Direct dependency references require acquisition policy")
                continue
            value["constraints" if constraint else "requirements"].append(str(requirement))
        active.remove(relative)

    for name in value["selected_requirement_files"]:
        visit(name, root, False)
    for name in ("pyproject.toml", "setup.cfg", "setup.py"):
        path = root / name
        if path.is_file() and not path.is_symlink():
            value["input_hashes"][name] = hashlib.sha256(path.read_bytes()).hexdigest()
    if project.get("metadata_required", False) or any(
        "Dynamic" in reason or "Legacy setup.py" in reason for reason in project["unresolved"]
    ):
        value["blockers"].append("Dynamic project metadata requires isolated build resolution")
    for name, version in (toolchain or {}).items():
        value["toolchain_constraints"].append(f"{canonicalize_name(name)}=={version}")

    # Exact declared pins can be checked without inventing candidate versions.
    grouped: dict[str, list[Requirement]] = defaultdict(list)
    for raw in [*value["requirements"], *value["constraints"], *value["toolchain_constraints"]]:
        requirement = Requirement(raw)
        if requirement.marker is None:
            grouped[canonicalize_name(requirement.name)].append(requirement)
    required_names = {
        canonicalize_name(Requirement(raw).name)
        for raw in [*value["requirements"], *value["toolchain_constraints"]]
    }
    for name, declarations in grouped.items():
        if name not in required_names:
            continue
        pins = [
            s.version
            for row in declarations
            for s in row.specifier
            if s.operator == "==" and "*" not in s.version
        ]
        if pins and not any(
            all(row.specifier.contains(pin) for row in declarations) for pin in pins
        ):
            value["blockers"].append(f"Conflicting declared versions for {name}")
    for field in ("requirements", "constraints", "blockers", "toolchain_constraints"):
        value[field] = sorted(set(value[field]))
    if value["blockers"]:
        value["status"] = "blocked"
    value["identity"] = hashlib.sha256(
        json.dumps(value, sort_keys=True, separators=(",", ":")).encode()
    ).hexdigest()
    return value
