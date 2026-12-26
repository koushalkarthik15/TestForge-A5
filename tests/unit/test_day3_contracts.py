"""Migration and evidence requirements for measured mutation states."""

import pytest

from testforge.core.events import Event
from testforge.core.migrations import read_event
from testforge.core.models import FunctionState
from testforge.core.state_migrations import read_function_state


def test_old_state_has_no_invented_measurements() -> None:
    old = dict(schema_v=4, function_id="a.py::f", source_hash="a" * 64)
    state = read_function_state(old)
    assert state.schema_v == 5
    assert state.mutation_current is None
    assert state.mutation_baseline is None
    assert old["schema_v"] == 4
    with pytest.raises(ValueError):
        FunctionState(function_id="a.py::f", source_hash="a" * 64, status="DONE_TARGET_MET")


def test_new_mutation_event_requires_backend_but_old_event_stays_unknown() -> None:
    data = dict(
        run_id="r",
        node="mutation",
        event="MUTATION_COMPLETED",
        ts="2026-11-01T00:00:00Z",
        config_hash="a" * 64,
        tool_sha="uncommitted",
    )
    with pytest.raises(ValueError):
        Event(**data)
    current = Event(**data, mutation_backend="cosmic-ray", mutation_backend_version="8.7.0")
    assert current.schema_v == 4
    old = read_event(dict(data, schema_v=3))
    assert old.mutation_backend is None
    assert old.legacy_schema_v == 3


def test_legacy_states_cannot_backdate_tf_measurement_support() -> None:
    old = dict(schema_v=4, function_id="a.py::f", source_hash="a" * 64)
    with pytest.raises(ValueError):
        read_function_state(dict(old, method="TF"))
    with pytest.raises(ValueError):
        read_function_state(dict(old, mutation_status="measured"))
