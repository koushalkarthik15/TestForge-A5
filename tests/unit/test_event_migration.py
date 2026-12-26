import pytest

from testforge.core.events import Event
from testforge.core.migrations import read_event


def payload(version: int = 1) -> dict[str, object]:
    return dict(
        schema_v=version,
        run_id="old",
        node="safety",
        event="SAFETY_CHECKED",
        ts="2026-10-31T12:00:00Z",
        config_hash="a" * 64,
        tool_sha="unversioned",
    )


def test_v1_migration_changes_only_version_and_keeps_input() -> None:
    old = payload()
    migrated = read_event(old)
    assert migrated.schema_v == 4
    assert old["schema_v"] == 1
    assert migrated == Event.model_validate({**old, "schema_v": 4, "legacy_schema_v": 1})


def test_warning_is_v2_only() -> None:
    warning = {**payload(2), "decision": "warn", "reason_code": "SAFETY_WARN"}
    assert read_event(warning).reason_code.value == "SAFETY_WARN"
    with pytest.raises(ValueError):
        read_event({**warning, "schema_v": 1})
    with pytest.raises(ValueError):
        read_event(payload(99))


def test_frozen_v1_schema_excludes_new_warning() -> None:
    import json
    from pathlib import Path

    schema = json.loads(Path("docs/schemas/event-v1.json").read_text())
    assert schema["properties"]["schema_v"]["const"] == 1
    assert "SAFETY_WARN" not in schema["$defs"]["ReasonCode"]["enum"]
