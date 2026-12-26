"""Publish readiness failures through the existing stored-run viewer contract."""

import json
from pathlib import Path
from typing import Any
from uuid import uuid4

from testforge.core.config import Settings
from testforge.gen.pipeline import clean
from testforge.mutation.backends import backend_version
from testforge.store.artifacts import put_json
from testforge.store.db import RunStore
from testforge.store.derived import rebuild_views


def publish_readiness_failure(
    directory: Path,
    settings: Settings,
    mode: str,
    elapsed: float,
    credentials: tuple[str, ...] = (),
) -> dict[str, Any] | None:
    """Register a fresh failed setup without replacing an already registered run."""
    path = directory / "readiness.json"
    if path.is_symlink() or not path.is_file() or (directory / "run.sqlite").exists():
        return None
    readiness = clean(json.loads(path.read_text()), credentials)
    if readiness.get("status") != "blocked":
        return None
    report = {
        "schema_v": 2,
        "run_id": str(uuid4()),
        "status": "failed",
        "mode": mode,
        "execution_mode": "docker isolated",
        "functions": [],
        "selected_function_ids": None,
        "network_calls": 0,
        "mutation_backend": settings.mutation_backend,
        "mutation_backend_version": backend_version(settings.mutation_backend),
        "effective_config": settings.model_dump(),
        "config_hash": settings.config_hash,
        "counters": {
            "llm_calls": 0,
            "input_tokens": 0,
            "output_tokens": 0,
            "mutation_seconds": 0,
            "wall_seconds": elapsed,
        },
        "setup_failure": readiness["checks"][-1],
        "readiness_artifact": put_json(directory / "artifacts", readiness),
    }
    store = RunStore(directory / "run.sqlite")
    try:
        store.save("runs", report["run_id"], report)
    finally:
        store.close()
    (directory / "report.json").write_text(json.dumps(report, indent=2) + "\n")
    rebuild_views(directory)
    return report
