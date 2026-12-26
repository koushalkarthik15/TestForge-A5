"""Prepare editable prefix artifacts in an unprivileged readonly-root sandbox."""

import hashlib
import json
import tarfile
import zipfile
from pathlib import Path, PurePosixPath
from typing import Any

from packaging.utils import canonicalize_name
from packaging.version import Version

from testforge.core.config import Settings
from testforge.exec.sandbox import snapshot
from testforge.mutation.container import WarmContainer


def validate_expansion(folder: Path, budget_mb: int) -> None:
    """Bound wheel expansion before root installation starts."""
    size = 0
    for path in folder.iterdir():
        with zipfile.ZipFile(path) as archive:
            for entry in archive.infolist():
                relative = PurePosixPath(entry.filename)
                if relative.is_absolute() or ".." in relative.parts:
                    raise ValueError("Wheel archive paths must remain relative")
                size += entry.file_size
                if size > budget_mb * 1024 * 1024:
                    raise ValueError("Wheel unpacking exceeds its configured budget")


def validate_install_archive(path: Path, budget_mb: int) -> None:
    """Permit regular prefix outputs with bounded expansion and safe relative paths."""
    size = 0
    with tarfile.open(path) as archive:
        for entry in archive.getmembers():
            name = PurePosixPath(entry.name)
            if name.is_absolute() or ".." in name.parts or not name.parts:
                raise ValueError("Unsafe editable installation path")
            if name.parts[0] not in {"lib", "bin", "share", "include"}:
                raise ValueError("Editable installation must stay inside its prefix")
            if not (entry.isfile() or entry.isdir()) or entry.mode & 0o6000:
                raise ValueError("Unsupported editable file type or permissions")
            size += entry.size
            if size > budget_mb * 1024 * 1024:
                raise ValueError("Editable installation exceeds its unpacking budget")


def build_editable_install(
    target: Path, plan: dict[str, Any], image: str, output: Path, settings: Settings
) -> dict[str, Any]:
    """Let pip preserve editable metadata/RECORD while the target build stays isolated."""
    from testforge.exec.prepared import CORE_PACKAGES

    name = plan["package"]["name"]
    if not isinstance(name, str) or canonicalize_name(name) in CORE_PACKAGES | {
        "setuptools",
        "wheel",
        "testforge",
    }:
        raise ValueError("Editable target cannot replace preparation or mutation tools")
    if snapshot(target) != plan["source_hashes"]:
        raise ValueError("Target source changed before editable preparation")
    output.mkdir(parents=True, exist_ok=False)
    with WarmContainer(target, settings, output / "sandbox", image=image) as sandbox:
        suffix = "[" + ",".join(plan["selected_extras"]) + "]" if plan["selected_extras"] else ""
        raw = sandbox.execute(
            [
                "python",
                "-m",
                "pip",
                "--isolated",
                "--disable-pip-version-check",
                "install",
                "--no-index",
                "--no-deps",
                "--no-build-isolation",
                "--ignore-installed",
                "--no-compile",
                "--prefix",
                "/work/install",
                "--editable",
                "/work/repo" + suffix,
            ],
            settings.preparation_timeout_s,
        )
        if raw.timed_out or raw.native_status != "docker-exit=0":
            (output / "failure.json").write_text(
                json.dumps(
                    {
                        "stage": "editable_build",
                        "timed_out": raw.timed_out,
                        "native_status": raw.native_status,
                        "reason": "Check declared build requirements "
                        "and offline editable backend support",
                    },
                    indent=2,
                )
                + "\n"
            )
            raise RuntimeError(
                "Offline editable build failed. Inspect target-editable/failure.json."
            )
        archive_script = """from pathlib import Path
import tarfile
with tarfile.open('/work/editable-install.tar', 'w') as archive:
    for path in sorted(Path('/work/install').iterdir()):
        archive.add(path, arcname=path.name)
"""
        archived = sandbox.execute(["python", "-c", archive_script], settings.preparation_timeout_s)
        if archived.timed_out or archived.native_status != "docker-exit=0":
            raise RuntimeError("Editable installation archive could not be created")
        sandbox.save("/work/editable-install.tar", "editable-install.tar")
    archive = output / "sandbox/editable-install.tar"
    validate_install_archive(archive, settings.preparation_unpack_mb)
    if snapshot(target) != plan["source_hashes"]:
        raise ValueError("Target source changed during editable preparation")
    with archive.open("rb") as stream:
        digest = hashlib.file_digest(stream, "sha256").hexdigest()
    result = {
        "name": name,
        "declared_version": plan["package"].get("version"),
        "archive": str(archive.resolve()),
        "sha256": digest,
        "source_identity": hashlib.sha256(
            json.dumps(plan["source_hashes"], sort_keys=True).encode()
        ).hexdigest(),
    }
    (output / "editable-build.json").write_text(json.dumps(result, indent=2) + "\n")
    return result


def verify_editable_install(
    target: Path, image: str, build: dict[str, Any], output: Path, settings: Settings
) -> dict[str, Any]:
    """Verify the installed distribution records its editable disposable source origin."""
    with WarmContainer(target, settings, output, image=image) as sandbox:
        raw = sandbox.execute(
            [
                "python",
                "-c",
                "import importlib.metadata,json,sys; "
                "dist=importlib.metadata.distribution(sys.argv[1]); "
                "print('TESTFORGE_EDITABLE='+json.dumps({'name':dist.metadata['Name'],'version':dist.version,"
                "'origin':json.loads(dist.read_text('direct_url.json') or '{}')}))",
                build["name"],
            ],
            settings.preparation_timeout_s,
        )
        records = [
            line for line in raw.output.splitlines() if line.startswith("TESTFORGE_EDITABLE=")
        ]
        if raw.timed_out or raw.native_status != "docker-exit=0" or len(records) != 1:
            raise ValueError("Editable distribution metadata is unavailable")
        metadata = json.loads(records[0].split("=", 1)[1])
        if metadata["origin"].get("url") != "file:///work/repo" or not metadata["origin"].get(
            "dir_info", {}
        ).get("editable"):
            raise ValueError("Target installation is not editable at the disposable source path")
        if canonicalize_name(metadata["name"]) != canonicalize_name(build["name"]):
            raise ValueError("Installed distribution does not match the target package")
        declared = build.get("declared_version")
        if isinstance(declared, str) and not declared.startswith(("attr:", "file:")):
            if Version(metadata["version"]) != Version(declared):
                raise ValueError("Installed target version differs from declared metadata")
    result = {**build, "metadata": metadata, "status": "verified"}
    (output / "editable-verification.json").write_text(json.dumps(result, indent=2) + "\n")
    return result
