"""Read backend metadata only in a disposable networkless, unprivileged container."""

import copy
import json
import re
from email.parser import Parser
from pathlib import Path
from typing import Any

from packaging.markers import default_environment
from packaging.requirements import Requirement
from packaging.specifiers import SpecifierSet
from packaging.utils import canonicalize_name
from packaging.version import Version

from testforge.core.config import Settings
from testforge.exec.sandbox import snapshot
from testforge.mutation.container import WarmContainer

# Executed only by WarmContainer. Neither backend imports nor hooks run on the host.
SCRIPT = r"""
import contextlib
import importlib
import json
import os
from pathlib import Path
import sys
import zipfile

config = json.loads(sys.argv[1])
result = {"status": "failed"}
try:
    assert os.getuid() != 0
    repo = Path("/work/repo").resolve()
    paths = [(repo / value).resolve() for value in config["backend_path"]]
    assert all(path.is_relative_to(repo) and path.is_dir() for path in paths)
    sys.path[:0] = [str(path) for path in paths]
    module, _, attribute = config["backend"].partition(":")
    with (
        open(os.devnull, "w") as sink,
        contextlib.redirect_stdout(sink),
        contextlib.redirect_stderr(sink),
    ):
        backend = importlib.import_module(module)
        if paths:
            assert any(Path(backend.__file__).resolve().is_relative_to(path) for path in paths)
        for part in attribute.split(".") if attribute else []:
            backend = getattr(backend, part)
        if config["operation"] == "requirements":
            hook = getattr(backend, "get_requires_for_build_wheel", None)
            result = {"status": "ok", "requirements": hook({}) if hook else []}
        else:
            destination = Path("/work/metadata")
            destination.mkdir()
            hook = getattr(backend, "prepare_metadata_for_build_wheel", None)
            if hook:
                name = hook(str(destination), {})
                assert (
                    isinstance(name, str)
                    and Path(name).name == name
                    and name.endswith(".dist-info")
                )
                directory = destination / name
                path = directory / "METADATA"
                assert not directory.is_symlink() and not path.is_symlink()
                assert (
                    path.resolve().is_relative_to(destination)
                    and path.stat().st_size <= config["limit"]
                )
                metadata = path.read_text()
            else:
                name = backend.build_wheel(str(destination), {})
                assert isinstance(name, str) and Path(name).name == name and name.endswith(".whl")
                path = destination / name
                assert not path.is_symlink() and path.stat().st_size <= config["archive_limit"]
                with zipfile.ZipFile(path) as archive:
                    entries = [
                        item
                        for item in archive.infolist()
                        if item.filename.endswith(".dist-info/METADATA")
                        and item.filename.count("/") == 1
                    ]
                    assert len(entries) == 1 and entries[0].file_size <= config["limit"]
                    metadata = archive.read(entries[0]).decode("utf-8")
            result = {"status": "ok", "metadata": metadata}
except BaseException:
    result = {"status": "failed"}
encoded = json.dumps(result)
if len(encoded.encode()) > config["limit"]:
    encoded = json.dumps({"status": "failed"})
Path("/work/metadata-result.json").write_text(encoded)
"""


def target_markers(runtime: dict[str, Any]) -> dict[str, str]:
    """Reject incomplete target marker evidence instead of falling back to the host."""
    values = runtime.get("marker_environment", {})
    if not isinstance(values, dict) or set(default_environment()) - values.keys():
        raise ValueError("Metadata discovery needs the measured target marker environment")
    if not all(isinstance(value, str) for value in values.values()):
        raise ValueError("Invalid target marker environment")
    return dict(values)


def dependency_rows(
    values: list[str], runtime: dict[str, Any], extra: str = ""
) -> list[dict[str, Any]]:
    environment = {**target_markers(runtime), "extra": extra}
    result = []
    for raw in values:
        try:
            requirement = Requirement(raw)
        except ValueError:
            raise ValueError("Invalid isolated dependency declaration") from None
        if requirement.marker and not requirement.marker.evaluate(environment):
            continue
        result.append(
            {
                "name": requirement.name,
                "specifier": str(requirement.specifier),
                "marker": None,
                "extras": sorted(requirement.extras),
                # Active URL references block acquisition without persisting credentials.
                "direct_reference": requirement.url is not None,
            }
        )
    return result


def parse_metadata(text: str, runtime: dict[str, Any]) -> dict[str, Any]:
    """Validate Core Metadata and resolve markers using the measured target runtime."""
    try:
        message = Parser().parsestr(text)
        if any(len(message.get_all(key, [])) != 1 for key in ("Name", "Version")):
            raise ValueError
        if len(message.get_all("Requires-Python", [])) > 1:
            raise ValueError
        name = canonicalize_name(str(message["Name"]), validate=True)
        version = str(Version(str(message["Version"])))
        python = message["Requires-Python"]
        if python is not None:
            SpecifierSet(python)
        extras = [
            canonicalize_name(value, validate=True)
            for value in message.get_all("Provides-Extra", [])
        ]
        if len(extras) != len(set(extras)):
            raise ValueError
        requirements = message.get_all("Requires-Dist", [])
        base = dependency_rows(requirements, runtime)
        return {
            "name": name,
            "version": version,
            "requires_python": python,
            "runtime_dependencies": base,
            "optional_dependencies": {
                extra: [
                    row for row in dependency_rows(requirements, runtime, extra) if row not in base
                ]
                for extra in extras
            },
        }
    except (ValueError, TypeError, KeyError):
        raise ValueError("Invalid isolated package metadata") from None


def merge_metadata(
    project: dict[str, Any], metadata: dict[str, Any], identity: str
) -> dict[str, Any]:
    result = copy.deepcopy(project)
    result["package"].update(name=metadata["name"], version=metadata["version"])
    for key in ("requires_python", "runtime_dependencies", "optional_dependencies"):
        result[key] = copy.deepcopy(metadata[key])
    result["test_extras"] = sorted(
        set(result["optional_dependencies"]) & {"test", "tests", "testing", "dev"}
    )
    result["metadata_required"] = False
    result["metadata_identity"] = identity
    result["unresolved"] = [
        reason
        for reason in result["unresolved"]
        if not reason.startswith(("Dynamic", "Legacy setup.py"))
    ]
    return result


def discover_metadata(
    target: Path,
    image: str,
    output: Path,
    settings: Settings,
    project: dict[str, Any],
    *,
    operation: str = "metadata",
) -> dict[str, Any]:
    """Execute a single backend hook phase; never log backend output or exception text."""
    if operation not in {"metadata", "requirements"}:
        raise ValueError("Invalid metadata operation")
    paths = project["package"].get("backend_path", [])
    if not isinstance(paths, list) or any(
        not isinstance(path, str)
        or not path
        or Path(path).is_absolute()
        or ".." in Path(path).parts
        or "\\" in path
        or ":" in path
        for path in paths
    ):
        raise ValueError("Invalid build backend path")
    backend = project["package"].get("build_backend") or "setuptools.build_meta:__legacy__"
    if not isinstance(backend, str) or not re.fullmatch(
        r"[A-Za-z_]\w*(?:\.[A-Za-z_]\w*)*(?::[A-Za-z_]\w*(?:\.[A-Za-z_]\w*)*)?", backend
    ):
        raise ValueError("Invalid build backend")
    before = snapshot(target)
    limit = settings.sandbox_output_mb * 1024 * 1024
    try:
        with WarmContainer(target, settings, output, image=image) as container:
            container.write("/work/discover-metadata.py", SCRIPT)
            config = {
                "backend": backend,
                "backend_path": paths,
                "limit": limit,
                "archive_limit": settings.preparation_unpack_mb * 1024 * 1024,
                "operation": operation,
            }
            execution = container.execute(
                ["python", "-I", "-B", "/work/discover-metadata.py", json.dumps(config)],
                settings.preparation_timeout_s,
            )
            if execution.timed_out or execution.native_status != "docker-exit=0":
                raise ValueError("Isolated metadata execution failed")
            raw = container.read("/work/metadata-result.json")
            if len(raw.encode()) > limit:
                raise ValueError("Isolated metadata exceeds output limit")
            data: Any = json.loads(raw)
            if not isinstance(data, dict) or data.get("status") != "ok":
                raise ValueError(
                    "Isolated metadata discovery failed; check offline build requirements"
                )
            if operation == "requirements":
                if not isinstance(data.get("requirements"), list) or not all(
                    isinstance(row, str) for row in data["requirements"]
                ):
                    raise ValueError("Invalid backend build requirements")
            elif not isinstance(data.get("metadata"), str):
                raise ValueError("Invalid backend metadata")
            return dict(data)
    except (OSError, RuntimeError, ValueError):
        raise ValueError(
            "Isolated metadata discovery failed. "
            "Inspect offline build requirements and backend support"
        ) from None
    finally:
        if snapshot(target) != before:
            raise ValueError("Original source changed during metadata discovery")
