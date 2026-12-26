"""Emit existing event envelopes with backend evidence in hash-addressed artifacts."""

from datetime import UTC, datetime
from pathlib import Path

from testforge.core.config import Settings
from testforge.core.events import Event, EventType
from testforge.core.reasons import ReasonCode
from testforge.mutation.backends import backend_version
from testforge.store.artifacts import put_json


def emit(
    directory: Path,
    settings: Settings,
    function_id: str,
    event: EventType,
    payload: object,
    reason: ReasonCode | None = None,
) -> None:
    """Keep schema v3 unchanged; its evidence reference resolves backend details."""
    ref = put_json(directory / "objects", payload)
    envelope = Event(
        run_id=directory.name,
        function_id=function_id,
        node="mutation",
        event=event,
        ts=datetime.now(UTC),
        config_hash=settings.config_hash,
        tool_sha="uncommitted",
        evidence=[ref],
        mutation_backend=settings.mutation_backend,
        mutation_backend_version=backend_version(settings.mutation_backend),
        decision="stop" if reason else "",
        reason_code=reason,
    )
    with (directory / "events.jsonl").open("a") as stream:
        stream.write(envelope.model_dump_json() + "\n")
