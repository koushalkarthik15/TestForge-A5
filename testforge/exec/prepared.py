"""Build dependency-only images offline from verified acquired wheels."""

import hashlib
import json
import subprocess
import tarfile
import tempfile
from pathlib import Path
from typing import Any
from uuid import uuid4

from packaging.utils import canonicalize_name

from testforge.core.config import Settings
from testforge.exec.environment import inspect_runtime
from testforge.exec.guard import execution_guard
from testforge.exec.sandbox import snapshot
from testforge.exec.wheels import verify_wheel_lock, wheel_requirements

CORE_PACKAGES = {"pytest", "coverage", "packaging", "cosmic-ray", "mutmut", "pip"}


def preparation_recipe_hash() -> str:
    """Bind prepared receipts to the actual preparation and certification code."""
    digest = hashlib.sha256()
    for name in (
        "prepared.py",
        "editable.py",
        "project.py",
        "preparation.py",
        "wheels.py",
        "_acquire.py",
        "environment.py",
        "guard.py",
        "certification.py",
    ):
        path = Path(__file__).with_name(name)
        digest.update(name.encode())
        if path.exists():
            digest.update(path.read_bytes())
    return digest.hexdigest()


def validate_acquisition(folder: Path, expected_plan: str) -> dict[str, Any]:
    data = json.loads((folder / "acquisition.json").read_text())
    if data.get("status") != "locked" or data.get("cleanup") != "complete":
        raise ValueError("Image preparation requires a locked, cleaned acquisition")
    if data["plan_identity"] != expected_plan:
        raise ValueError("Acquisition plan identity changed")
    lock: dict[str, Any] = json.loads((folder / "wheel-lock.json").read_text())
    if lock["identity"] != data["lock_identity"] or lock["image_id"] != data["image_id"]:
        raise ValueError("Acquisition lock identity changed")
    verify_wheel_lock(folder / "wheels", lock)
    if (folder / "requirements.lock").read_text() != wheel_requirements(lock):
        raise ValueError("Pip requirements lock changed")
    return lock


def build_prepared_image(
    acquisition: Path,
    output: Path,
    settings: Settings,
    *,
    expected_plan: str,
    base_runtime: dict[str, Any] | None = None,
    editable_archive: Path | None = None,
    editable_name: str | None = None,
) -> dict[str, Any]:
    """Install only locked wheels in a bounded networkless preparation container."""
    lock = validate_acquisition(acquisition, expected_plan)
    from testforge.exec.editable import validate_expansion, validate_install_archive

    validate_expansion(acquisition / "wheels", settings.preparation_unpack_mb)
    if editable_archive is not None:
        validate_install_archive(editable_archive, settings.preparation_unpack_mb)
    output.mkdir(parents=True, exist_ok=False)
    manifest: dict[str, Any] = {
        "schema_v": 1,
        "status": "building",
        "base_image_id": lock["image_id"],
        "plan_identity": expected_plan,
        "lock_identity": lock["identity"],
        "recipe_hash": preparation_recipe_hash(),
        "config_hash": settings.config_hash,
        "acquisition": str(acquisition.resolve()),
    }
    path = output / "prepared-image.json"

    def save() -> None:
        pending = path.with_suffix(".pending")
        pending.write_text(json.dumps(manifest, indent=2) + "\n")
        pending.replace(path)

    def docker(*args: str, **kwargs: Any) -> subprocess.CompletedProcess[bytes]:
        return subprocess.run(
            ["docker", *args],
            check=True,
            capture_output=True,
            timeout=settings.preparation_timeout_s,
            **kwargs,
        )

    save()
    name = "testforge-prepare-" + uuid4().hex
    active = False
    try:
        runtime = base_runtime or inspect_runtime(lock["image_id"], settings)
        active = True
        docker(
            "run",
            "-d",
            "--name",
            name,
            "--user",
            "0:0",
            "--network",
            "none",
            "--memory",
            f"{settings.sandbox_memory_mb}m",
            "--cpus",
            "1",
            "--pids-limit",
            "256",
            "--cap-drop",
            "ALL",
            "--security-opt",
            "no-new-privileges",
            lock["image_id"],
        )
        with tempfile.TemporaryFile() as stream:
            with tarfile.open(fileobj=stream, mode="w") as archive:
                for row in lock["packages"]:
                    archive.add(
                        acquisition / "wheels" / row["filename"],
                        arcname="wheels/" + row["filename"],
                    )
                archive.add(acquisition / "requirements.lock", arcname="requirements.lock")
                if editable_archive is not None:
                    archive.add(editable_archive, arcname="editable-install.tar")
            stream.seek(0)
            docker(
                "exec",
                "-i",
                name,
                "python",
                "-c",
                "import sys,tarfile; tarfile.open(fileobj=sys.stdin.buffer,mode='r|')"
                ".extractall('/tmp/testforge-preparation',filter='data')",
                stdin=stream,
            )
        if editable_name is not None:
            docker(
                "exec",
                name,
                "python",
                "-m",
                "pip",
                "--isolated",
                "uninstall",
                "--yes",
                editable_name,
            )
        docker(
            "exec",
            name,
            "python",
            "-m",
            "pip",
            "--isolated",
            "--disable-pip-version-check",
            "install",
            "--no-index",
            "--no-deps",
            "--require-hashes",
            "--upgrade",
            "--no-compile",
            "--find-links",
            "/tmp/testforge-preparation/wheels",
            "-r",
            "/tmp/testforge-preparation/requirements.lock",
        )
        if editable_archive is not None:
            docker(
                "exec",
                name,
                "/bin/tar",
                "--extract",
                "--no-same-owner",
                "--file",
                "/tmp/testforge-preparation/editable-install.tar",
                "--directory",
                "/usr/local",
            )
        # No Python process is started as root after installing untrusted artifacts.
        docker("exec", name, "/bin/rm", "--recursive", "--force", "/tmp/testforge-preparation")
        tag = "testforge-prepared:" + lock["identity"][:20] + "-" + uuid4().hex[:8]
        image = docker("commit", "--change", "USER 10001:10001", name, tag).stdout.decode().strip()
        manifest.update(image_id=image, image_tag=tag)
        docker("rm", "--force", name)
        active = False
        measured = inspect_runtime(image, settings)
        if measured.get("dependency_check") != 0:
            raise ValueError("Prepared image failed dependency consistency checks")
        before = {canonicalize_name(k): v for k, v in runtime["packages"].items()}
        after = {canonicalize_name(k): v for k, v in measured["packages"].items()}
        if runtime["python"] != measured["python"]:
            raise ValueError("Prepared image changed its Python interpreter")
        if any(after.get(k) != v for k, v in before.items() if k in CORE_PACKAGES):
            raise ValueError("Prepared image changed its certified toolchain versions")
        if any(after.get(row["name"]) != row["version"] for row in lock["packages"]):
            raise ValueError("Prepared image does not contain its locked distributions")
        user = (
            docker("image", "inspect", "--format", "{{.Config.User}}", image)
            .stdout.decode()
            .strip()
        )
        if user != "10001:10001":
            raise ValueError("Prepared execution image must use the unprivileged runner")
        manifest.update(
            status="built",
            runtime=measured,
            dependency_check="passed",
            certification="unavailable: exact-image contract checks are pending",
        )
        save()
        return manifest
    except BaseException as error:
        manifest.update(status="failed", failure_type=type(error).__name__)
        save()
        if isinstance(error, (OSError, ValueError, subprocess.SubprocessError)):
            raise RuntimeError(
                "Offline image preparation failed. Inspect prepared-image.json; "
                "check declared conflicts, locked wheels and preparation limits."
            ) from None
        raise
    finally:
        if active:
            try:
                subprocess.run(["docker", "rm", "--force", name], capture_output=True, timeout=30)
            except (OSError, subprocess.SubprocessError):
                pass


def cached_environment(path: Path, plan_identity: str, settings: Settings) -> dict[str, Any] | None:
    """Only complete receipts with intact proofs can be reused offline."""
    from testforge.mutation.backends import backend_version
    from testforge.mutation.registry import BackendRegistry

    try:
        binding: dict[str, Any] = json.loads(path.read_text())
        if binding["plan_identity"] != plan_identity:
            return None
        receipt = Path(binding["receipt"])
        if hashlib.sha256(receipt.read_bytes()).hexdigest() != binding["receipt_sha256"]:
            return None
        if not BackendRegistry(receipt).enabled(
            settings.mutation_backend,
            backend_version(settings.mutation_backend),
            binding["image_id"],
        ):
            return None
        return binding
    except (OSError, KeyError, TypeError, ValueError):
        return None


def prepare_environment(
    target: Path,
    plan: dict[str, Any],
    image: str,
    runtime: dict[str, Any],
    output: Path,
    settings: Settings,
    *,
    mode: str,
) -> dict[str, Any] | None:
    """Reuse certified environments in replay; prepare and certify only in live mode."""
    from testforge.exec.certification import certify_prepared_image
    from testforge.exec.wheels import acquire_wheels
    from testforge.mutation.backends import backend_version
    from testforge.mutation.registry import BackendRegistry, implementation_fingerprint

    if plan["status"] != "inputs_resolved":
        return None
    identity = hashlib.sha256(
        json.dumps(
            [
                image,
                plan["identity"],
                settings.mutation_backend,
                implementation_fingerprint(),
                preparation_recipe_hash(),
            ]
        ).encode()
    ).hexdigest()
    cache = output.parent / ".testforge-prepared" / (identity + ".json")
    cache.parent.mkdir(parents=True, exist_ok=True)
    if cache.parent.is_symlink():
        raise ValueError("Preparation cache directory must not be a symlink")
    with execution_guard(cache.with_suffix(".lock"), wait_s=settings.preparation_timeout_s):
        if plan.get("package", {}).get("enabled") and snapshot(target) != plan["source_hashes"]:
            raise ValueError("Editable target source inputs changed during the run")
        # Recheck metadata consumed before network acquisition or installation.
        for name, expected in plan.get("input_hashes", {}).items():
            path = target / name
            if (
                not path.resolve().is_relative_to(target.resolve())
                or any(part.is_symlink() for part in (path, *path.parents) if part != target)
                or hashlib.sha256(path.read_bytes()).hexdigest() != expected
            ):
                raise ValueError("Dependency preparation inputs changed during the run")
        binding = cached_environment(cache, plan["identity"], settings)
        if binding is not None:
            binding["runtime"] = inspect_runtime(binding["image_id"], settings)
            binding["cache"] = "hit"
            return binding
        if mode != "live-record":
            return None
        acquisition = output / "dependency-acquisition"
        acquire_wheels(plan, image, acquisition, settings)
        folder = output / "prepared-environment"
        if plan["package"]["enabled"]:
            from testforge.exec.editable import build_editable_install, verify_editable_install

            dependency = build_prepared_image(
                acquisition,
                output / "build-environment",
                settings,
                expected_plan=plan["identity"],
                base_runtime=runtime,
            )
            editable = build_editable_install(
                target,
                plan,
                dependency["image_id"],
                output / "target-editable",
                settings,
            )
            prepared = build_prepared_image(
                acquisition,
                folder,
                settings,
                expected_plan=plan["identity"],
                base_runtime=runtime,
                editable_archive=Path(editable["archive"]),
                editable_name=editable["name"],
            )
            verification_dir = folder / "editable-verification"
            verify_editable_install(
                target, prepared["image_id"], editable, verification_dir, settings
            )
            proof = verification_dir / "editable-verification.json"
            prepared["editable_target"] = {
                "path": str(proof.resolve()),
                "sha256": hashlib.sha256(proof.read_bytes()).hexdigest(),
            }
            (folder / "prepared-image.json").write_text(json.dumps(prepared, indent=2) + "\n")
        else:
            prepared = build_prepared_image(
                acquisition,
                folder,
                settings,
                expected_plan=plan["identity"],
                base_runtime=runtime,
            )
        receipt = certify_prepared_image(folder / "prepared-image.json", settings)
        registry = BackendRegistry(receipt)
        if not registry.enabled(
            settings.mutation_backend,
            backend_version(settings.mutation_backend),
            prepared["image_id"],
        ):
            raise RuntimeError(
                "Prepared image is not enabled. "
                "Optional backend prepared-image approval is separate. "
                "Inspect prepared-environment/certification/enablement.json."
            )
        binding = {
            "schema_v": 1,
            "image_id": prepared["image_id"],
            "base_image_id": image,
            "plan_identity": plan["identity"],
            "receipt": str(receipt.resolve()),
            "receipt_sha256": hashlib.sha256(receipt.read_bytes()).hexdigest(),
        }
        staged = cache.with_suffix("." + uuid4().hex + ".pending")
        staged.write_text(json.dumps(binding, indent=2) + "\n")
        staged.replace(cache)
        return {**binding, "runtime": prepared["runtime"], "cache": "built"}
