"""Rebuild evaluation measurements from persisted event evidence, checking hashes."""

import hashlib
import json
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from testforge.core.config import Settings
from testforge.core.events import Event, EventType
from testforge.mutation.backends import backend_version
from testforge.mutation.models import MutationSnapshot
from testforge.store.artifacts import put_json
from testforge.store.db import RunStore


def record_measurement(
    store: RunStore, directory: Path, run_id: str, settings: Settings, row: dict[str, Any]
) -> None:
    ref = put_json(directory / "objects", {"evaluation_measurement_v": 1, "row": row})
    event = Event(
        run_id=run_id,
        function_id=row["function_ids"][0],
        node="evaluation",
        event=EventType.MUTATION_COMPLETED,
        ts=datetime.now(UTC),
        config_hash=settings.config_hash,
        tool_sha="uncommitted",
        mutation_backend=settings.mutation_backend,
        mutation_backend_version=backend_version(settings.mutation_backend),
        evidence=[ref],
    )
    store.save("events", run_id, event.model_dump(mode="json"))
    with (directory / "events.jsonl").open("a") as stream:
        stream.write(event.model_dump_json() + "\n")


def export_measurements(store: RunStore, directory: Path, run_id: str) -> list[dict[str, Any]]:
    rows = []
    for (payload,) in store.connection.execute(
        "SELECT payload FROM events WHERE run_id=? ORDER BY id", (run_id,)
    ):
        event = Event.model_validate_json(payload)
        if event.node != "evaluation" or event.event != EventType.MUTATION_COMPLETED:
            continue
        for reference in event.evidence:
            digest = reference.removeprefix("artifact:")
            raw = (directory / "objects" / f"{digest}.json").read_bytes()
            if hashlib.sha256(raw).hexdigest() != digest:
                raise ValueError("Evaluation artifact integrity mismatch")
            evidence = json.loads(raw)
            if evidence.get("evaluation_measurement_v") != 1:
                raise ValueError("Unsupported evaluation measurement evidence")
            row = evidence["row"]
            if row.get("mutation_score") is not None and not row.get("native_snapshot"):
                raise ValueError("Scored measurement missing native snapshot")
            if row.get("native_snapshot"):
                path = directory / row["native_snapshot"]
                if path.is_symlink() or not path.resolve().is_relative_to(directory.resolve()):
                    raise ValueError("Unsafe native snapshot path")
                raw_snapshot = path.read_bytes()
                if hashlib.sha256(raw_snapshot).hexdigest() != row["native_snapshot_sha256"]:
                    raise ValueError("Native snapshot integrity mismatch")
                snapshot = MutationSnapshot.model_validate_json(raw_snapshot)
                if snapshot.scores().raw != row["mutation_score"] or (
                    sorted(snapshot.selected_keys) != sorted(row["mutant_keys"])
                ):
                    raise ValueError("Measurement differs from native snapshot")
            rows.append(row)
    return rows
