import pytest

from testforge.core.migrations import read_event
from testforge.core.models import FunctionState
from testforge.core.state_migrations import read_function_state


@pytest.mark.parametrize(
    "event,reason",
    [
        ("MUTATION_CANARY_CHECKED", "ERROR_CANARY_FAILED"),
        ("MUTATION_CANARY_CHECKED", "ERROR_FLAKY_BASELINE"),
        ("MUTATION_EARLY_STOP", "STOP_MUTATION_TARGET_MET"),
        ("MUTATION_EARLY_STOP", "STOP_MUTATION_TARGET_IMPOSSIBLE"),
    ],
)
def test_approved_mutation_vocabulary_requires_new_event_version(event: str, reason: str) -> None:
    payload = dict(
        schema_v=3,
        run_id="r",
        node="mutation",
        event=event,
        reason_code=reason,
        decision="record",
        ts="2026-10-31T12:00:00Z",
        config_hash="a" * 64,
        tool_sha="uncommitted",
    )
    assert read_event(payload).reason_code.value == reason
    for version in (1, 2):
        with pytest.raises(ValueError):
            read_event({**payload, "schema_v": version})


def test_v2_event_and_v3_state_migrate_without_rewriting_originals() -> None:
    event = dict(
        schema_v=2,
        run_id="r",
        node="report",
        event="RUN_FINISHED",
        ts="2026-10-31T12:00:00Z",
        config_hash="a" * 64,
        tool_sha="uncommitted",
    )
    assert read_event(event).schema_v == 4
    assert event["schema_v"] == 2
    state = dict(schema_v=3, function_id="a.py::f", source_hash="a" * 64)
    assert read_function_state(state).schema_v == 5
    assert state["schema_v"] == 3
    with pytest.raises(ValueError):
        read_function_state({**state, "reason_code": "ERROR_CANARY_FAILED"})
    assert FunctionState(function_id="a.py::f", source_hash="a" * 64).schema_v == 5
