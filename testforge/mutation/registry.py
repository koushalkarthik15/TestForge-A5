"""Backend enablement receipts bind required contracts to the tested image."""

import hashlib
import json
from pathlib import Path

from testforge.core.resources import resource_path


def implementation_fingerprint() -> str:
    """Invalidate approval when the tested mutation implementation changes."""
    root = Path(__file__).resolve().parents[2]
    paths = {
        str(path.relative_to(root)): path
        for path in [
            *Path(__file__).parent.rglob("*.py"),
            root / "testforge/core/config.py",
            root / "testforge/core/defaults.yaml",
            root / "testforge/core/resources.py",
            root / "testforge/cli/__main__.py",
        ]
        if path.is_file()
    }
    for path in resource_path("docker/mutation").glob("*"):
        if path.is_file():
            paths["docker/mutation/" + path.name] = path
    digest = hashlib.sha256()
    for name, path in sorted(paths.items()):
        digest.update(name.encode())
        digest.update(path.read_bytes())
    return digest.hexdigest()


class BackendRegistry:
    """Experimental runs are allowed as checkpoints, never as demo/evaluation evidence."""

    def __init__(self, receipt: Path) -> None:
        self.receipt = receipt

    def enabled(self, backend: str, version: str, image_id: str) -> bool:
        """Require explicit pass evidence for all eight required contracts."""
        if not self.receipt.is_file():
            return False
        try:
            data = json.loads(self.receipt.read_text())
        except (OSError, ValueError):
            return False
        if not isinstance(data, dict):
            return False
        common = (
            (backend == "cosmic-ray" or data.get("demo_approved") is True)
            and data.get("backend") == backend
            and data.get("version") == version
            and data.get("image_id") == image_id
            and data.get("implementation_fingerprint") == implementation_fingerprint()
            and data.get("contracts") == {str(i): "passed" for i in range(1, 9)}
            and bool(data.get("evidence"))
        )

        if not common:
            return False
        if data.get("schema_version", 1) == 1:
            return True
        if data.get("schema_version") != 2:
            return False
        try:
            from testforge.exec.prepared import preparation_recipe_hash
            from testforge.exec.wheels import verify_wheel_lock

            def evidence(reference: dict[str, str]) -> Path:
                path = Path(reference["path"])
                if path.is_symlink() or not path.is_file():
                    raise ValueError("Missing preparation evidence")
                with path.open("rb") as stream:
                    digest = hashlib.file_digest(stream, "sha256").hexdigest()
                if digest != reference["sha256"]:
                    raise ValueError("Preparation evidence changed")
                return path

            prepared = json.loads(evidence(data["preparation"]).read_text())
            parent_path = evidence(data["parent_receipt"])
            parent = json.loads(parent_path.read_text())
            if parent.get("schema_version", 1) != 1:
                return False
            if not BackendRegistry(parent_path).enabled(
                backend, version, prepared["base_image_id"]
            ):
                return False
            if prepared["status"] != "built" or prepared["image_id"] != image_id:
                return False
            if prepared["recipe_hash"] != preparation_recipe_hash():
                return False
            lock_path = evidence(data["wheel_lock"])
            lock = json.loads(lock_path.read_text())
            if (
                lock["image_id"] != prepared["base_image_id"]
                or lock["identity"] != prepared["lock_identity"]
            ):
                return False
            if lock["plan_identity"] != prepared["plan_identity"]:
                return False
            verify_wheel_lock(lock_path.parent / "wheels", lock)
            if "editable_target" in prepared:
                editable = json.loads(evidence(prepared["editable_target"]).read_text())
                if editable["status"] != "verified":
                    return False
                evidence({"path": editable["archive"], "sha256": editable["sha256"]})
            for item in data["evidence"]:
                evidence(item)
            return True
        except (KeyError, ValueError, TypeError, OSError, AttributeError, RuntimeError):
            return False

    def require(self, backend: str, version: str, image_id: str) -> None:
        """Fail closed for demo/evaluation until a matching receipt exists."""
        if not self.enabled(backend, version, image_id):
            raise ValueError("Backend experimental: matching contract 1–8 receipt required")
