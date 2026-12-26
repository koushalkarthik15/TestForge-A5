"""Read-only replay availability for configured caches and certified backends."""

import json
from pathlib import Path
from typing import Any

from testforge.core.resources import resource_path
from testforge.mutation.registry import BackendRegistry
from testforge.mutation.runner import BACKEND_VERSIONS


def recording_directory(cache: Path | None, backend: str) -> Path | None:
    """Accept an explicit matching directory or its backend-version subdirectory."""
    if cache is None:
        return None
    expected = {"backend": backend, "version": BACKEND_VERSIONS[backend]}
    for directory in (cache, cache / f"{backend}-{BACKEND_VERSIONS[backend]}"):
        marker = directory / "mutation-backend.binding"
        try:
            compatible = (
                json.loads(marker.read_text()) == expected
                if marker.exists()
                else backend == "cosmic-ray"
            )
            if compatible and any(directory.glob("*.json")):
                return directory
        except (OSError, ValueError):
            continue
    return None


def replay_options(cache: Path | None) -> list[dict[str, Any]]:
    """Viewer reads never contact Docker or execute a target to list options."""
    options = []
    for name, version in BACKEND_VERSIONS.items():
        receipt = resource_path(f"docs/verification/{name}-enablement.json")
        try:
            data = json.loads(receipt.read_text())
            enabled = BackendRegistry(receipt).enabled(name, version, str(data["image_id"]))
        except (OSError, ValueError, KeyError):
            enabled = False
        recorded = recording_directory(cache, name) is not None
        reason = (
            "Certified backend and a matching recording directory are configured. "
            "Individual requests may still miss the cache."
            if enabled and recorded
            else "Compatible replay recording is unavailable."
            if enabled
            else "Matching backend certification and approval are unavailable."
        )
        options.append(
            dict(
                name=name,
                version=version,
                enabled=enabled,
                recording_available=recorded,
                available=enabled and recorded,
                reason=reason,
            )
        )
    return options
