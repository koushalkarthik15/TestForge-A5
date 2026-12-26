"""Acquire wheels separately from target execution and verify immutable hash locks."""

import hashlib
import json
import re
import subprocess
import zipfile
from email.parser import BytesParser
from pathlib import Path
from typing import Any
from uuid import uuid4

from packaging.requirements import Requirement
from packaging.utils import canonicalize_name, parse_wheel_filename
from packaging.version import Version

from testforge.core.config import Settings


def lock_wheels(folder: Path, plan_id: str, image_id: str, budget_mb: int) -> dict[str, Any]:
    """Read wheel metadata without extracting or importing package contents."""
    packages = []
    names = set()
    total = 0
    for path in sorted(folder.iterdir()):
        if path.is_symlink() or not path.is_file() or path.suffix != ".whl":
            raise ValueError("Acquired artifacts must be regular wheel files")
        total += path.stat().st_size
        if total > budget_mb * 1024 * 1024:
            raise ValueError("Wheel acquisition exceeded its download budget")
        try:
            name, version, _, _ = parse_wheel_filename(path.name)
            with zipfile.ZipFile(path) as archive:
                metadata = [
                    entry
                    for entry in archive.infolist()
                    if entry.filename.endswith(".dist-info/METADATA")
                    and entry.filename.count("/") == 1
                ]
                if len(metadata) != 1 or metadata[0].file_size > budget_mb * 1024 * 1024:
                    raise ValueError("Invalid wheel metadata")
                headers = BytesParser().parsebytes(archive.read(metadata[0]))
            if (
                canonicalize_name(str(headers["Name"])) != name
                or Version(str(headers["Version"])) != version
            ):
                raise ValueError("Wheel metadata disagrees with its filename")
        except (ValueError, zipfile.BadZipFile, KeyError):
            raise ValueError("Invalid wheel artifact or metadata") from None
        if name in names:
            raise ValueError("Duplicate distribution in acquired wheel artifacts")
        names.add(name)
        with path.open("rb") as stream:
            digest = hashlib.file_digest(stream, "sha256").hexdigest()
        packages.append(
            {
                "name": name,
                "version": str(version),
                "filename": path.name,
                "sha256": digest,
                "size_bytes": path.stat().st_size,
            }
        )
    result: dict[str, Any] = {
        "schema_v": 1,
        "plan_identity": plan_id,
        "image_id": image_id,
        "download_mb": budget_mb,
        "packages": packages,
    }
    result["identity"] = hashlib.sha256(json.dumps(result, sort_keys=True).encode()).hexdigest()
    return result


def wheel_requirements(lock: dict[str, Any]) -> str:
    """Render only exact versions and hashes established by the verified bundle."""
    return "".join(
        f"{row['name']}=={row['version']} --hash=sha256:{row['sha256']}\n"
        for row in lock["packages"]
    )


def verify_wheel_lock(folder: Path, lock: dict[str, Any]) -> None:
    """Reject removed, extra or modified artifacts before reuse."""
    current = lock_wheels(folder, lock["plan_identity"], lock["image_id"], lock["download_mb"])
    if current != lock:
        raise ValueError("Wheel artifact hashes or lock identity changed")


def export_wheels(name: str, destination: Path, settings: Settings) -> None:
    """Stream tmpfs artifacts through exec and check their container-side hashes."""
    listing = """import hashlib
import json
from pathlib import Path

rows = []
for path in sorted(Path('/work/wheels').iterdir()):
    assert path.is_file() and not path.is_symlink() and path.suffix == '.whl'
    with path.open('rb') as stream:
        digest = hashlib.file_digest(stream, 'sha256').hexdigest()
    rows.append({'name': path.name, 'size': path.stat().st_size, 'sha256': digest})
print(json.dumps(rows))
"""
    raw = subprocess.run(
        ["docker", "exec", name, "python", "-c", listing],
        check=True,
        capture_output=True,
        text=True,
        timeout=settings.preparation_timeout_s,
    )
    records = json.loads(raw.stdout)
    total = 0
    for row in records:
        filename = row["name"]
        if Path(filename).name != filename or not filename.endswith(".whl"):
            raise ValueError("Unsafe wheel filename returned by container")
        total += row["size"]
        if total > settings.preparation_download_mb * 1024 * 1024:
            raise ValueError("Wheel export exceeds its download budget")
        target = destination / filename
        with target.open("xb") as stream:
            subprocess.run(
                [
                    "docker",
                    "exec",
                    name,
                    "python",
                    "-c",
                    "import pathlib,sys,shutil; "
                    "p=pathlib.Path('/work/wheels')/sys.argv[1]; "
                    "assert p.is_file() and not p.is_symlink(); "
                    "f=p.open('rb'); shutil.copyfileobj(f,sys.stdout.buffer)",
                    filename,
                ],
                check=True,
                stdout=stream,
                stderr=subprocess.PIPE,
                timeout=settings.preparation_timeout_s,
            )
        with target.open("rb") as stream:
            digest = hashlib.file_digest(stream, "sha256").hexdigest()
        if target.stat().st_size != row["size"] or digest != row["sha256"]:
            raise ValueError("Exported wheel artifact hash disagrees with its source")


def acquire_wheels(
    plan: dict[str, Any], image_id: str, output: Path, settings: Settings
) -> dict[str, Any]:
    """Only trusted pip sees the network; no repository is mounted or executed."""
    if plan["status"] != "inputs_resolved":
        raise ValueError("Dependency acquisition requires unblocked preparation inputs")
    if not re.fullmatch(r"sha256:[0-9a-f]{64}", image_id):
        raise ValueError("Acquisition requires an immutable execution image ID")
    for text in [*plan["requirements"], *plan["constraints"], *plan["toolchain_constraints"]]:
        if Requirement(text).url:
            raise ValueError("Direct dependency references are unsupported for acquisition")
    output.mkdir(parents=True, exist_ok=False)
    manifest = {
        "schema_v": 1,
        "status": "acquiring",
        "plan_identity": plan["identity"],
        "image_id": image_id,
        "timeout_s": settings.preparation_timeout_s,
        "download_mb": settings.preparation_download_mb,
    }
    path = output / "acquisition.json"

    def save() -> None:
        pending = path.with_suffix(".pending")
        pending.write_text(json.dumps(manifest, indent=2) + "\n")
        pending.replace(path)

    save()
    name = "testforge-acquire-" + uuid4().hex
    staged = output / "pending-wheels"
    staged.mkdir()
    script = Path(__file__).with_name("_acquire.py").read_text()
    try:
        subprocess.run(
            [
                "docker",
                "run",
                "-d",
                "--name",
                name,
                "--network",
                "bridge",
                "--read-only",
                "--memory",
                f"{settings.sandbox_memory_mb}m",
                "--cpus",
                "1",
                "--pids-limit",
                "64",
                "--cap-drop",
                "ALL",
                "--security-opt",
                "no-new-privileges",
                "--tmpfs",
                f"/work:rw,uid=10001,gid=10001,size={settings.preparation_download_mb}m",
                "--tmpfs",
                f"/tmp:rw,uid=10001,gid=10001,size={settings.preparation_download_mb}m",
                image_id,
            ],
            check=True,
            capture_output=True,
            timeout=settings.preparation_timeout_s,
        )
        subprocess.run(
            ["docker", "exec", "-i", name, "python", "-c", script],
            input=json.dumps(
                {
                    "requirements": plan["requirements"],
                    "constraints": [*plan["constraints"], *plan["toolchain_constraints"]],
                }
            ),
            text=True,
            check=True,
            capture_output=True,
            timeout=settings.preparation_timeout_s,
        )
        export_wheels(name, staged, settings)
        lock = lock_wheels(staged, plan["identity"], image_id, settings.preparation_download_mb)
        verify_wheel_lock(staged, lock)
        staged.rename(output / "wheels")
        (output / "wheel-lock.json").write_text(json.dumps(lock, indent=2) + "\n")
        (output / "requirements.lock").write_text(wheel_requirements(lock))
        manifest.update(status="locked", lock_identity=lock["identity"])
        save()
        return lock
    except BaseException as error:
        manifest.update(status="failed", failure_type=type(error).__name__)
        save()
        if isinstance(error, (OSError, ValueError, subprocess.SubprocessError)):
            raise RuntimeError(
                "Wheel acquisition failed. Inspect acquisition.json and preserve this attempt. "
                "Check public-index access, declarations, version conflicts and configured budgets."
            ) from None
        raise
    finally:
        try:
            cleanup = subprocess.run(
                ["docker", "rm", "--force", name], capture_output=True, timeout=30
            )
            clean = cleanup.returncode == 0
        except (OSError, subprocess.SubprocessError):
            clean = False
        manifest["cleanup"] = "complete" if clean else "unavailable"
        if not clean and manifest["status"] == "locked":
            manifest["status"] = "cleanup_failed"
            save()
            raise RuntimeError("Acquisition container cleanup failed. Stop it before retrying.")
        save()
