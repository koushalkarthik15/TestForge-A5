import json
from pathlib import Path

import pytest
from pydantic import ValidationError

from testforge.core.config import Settings, load_settings
from testforge.core.events import Event, EventType
from testforge.core.models import Counters, FunctionState
from testforge.core.reasons import ReasonCode


def event_data() -> dict[str, object]:
    return {
        "run_id": "run-1",
        "node": "validity",
        "event": EventType.VALIDITY_CHECKED,
        "ts": "2026-10-31T08:00:00Z",
        "config_hash": "a" * 64,
        "tool_sha": "unversioned",
        "decision": "reject",
        "reason_code": ReasonCode.REJECT_FLAKY,
    }


def test_event_round_trip_and_schema_version() -> None:
    event = Event.model_validate(event_data())
    assert Event.model_validate_json(event.model_dump_json()) == event
    assert event.schema_v == 4
    with pytest.raises(ValidationError):
        Event.model_validate({**event_data(), "schema_v": 5})


def test_routing_decision_requires_reason() -> None:
    with pytest.raises(ValidationError, match="reason"):
        Event.model_validate({**event_data(), "reason_code": None})


@pytest.mark.parametrize(
    "field,value",
    [
        ("duration_ms", -1),
        ("evidence", ["not-an-artifact"]),
        ("reason_code", "INVENTED_REASON"),
        ("unexpected", True),
        ("ts", "2026-10-31T08:00:00"),
    ],
)
def test_event_rejects_invalid_envelope(field: str, value: object) -> None:
    with pytest.raises(ValidationError):
        Event.model_validate({**event_data(), field: value})


def test_counters_reject_negative_and_fractional_counts() -> None:
    with pytest.raises(ValidationError):
        Counters(llm_calls=-1)
    with pytest.raises(ValidationError):
        Counters(input_tokens=1.5)


def test_function_lists_are_independent() -> None:
    first = FunctionState(function_id="a.py::f", source_hash="a" * 64)
    second = FunctionState(function_id="a.py::g", source_hash="b" * 64)
    first.accepted_tests.append("artifact:" + "c" * 64)
    assert second.accepted_tests == []


def test_config_defaults_and_stable_hash(tmp_path: Path) -> None:
    settings = load_settings()
    assert (settings.max_attempts, settings.validity_reruns, settings.tau) == (4, 3, 0.7)
    path = tmp_path / "defaults.yaml"
    path.write_text("tau: 0.7\nmax_attempts: 4\n")
    assert load_settings(path).config_hash == settings.config_hash


@pytest.mark.parametrize(
    "changes",
    [
        {"tau": 1.1},
        {"max_attempts": 0},
        {"validity_reruns": 0},
        {"mutant_cap": -1},
        {"llm_temperature": -0.1},
        {"unknown": 1},
    ],
)
def test_invalid_configuration(changes: dict[str, object]) -> None:
    with pytest.raises(ValidationError):
        Settings.model_validate({**load_settings().model_dump(), **changes})


def test_all_reason_codes_are_documented() -> None:
    doc = Path("docs/EVENTS.md").read_text()
    assert all(reason.value in doc for reason in ReasonCode)


def test_generated_schema_matches_model() -> None:
    schema = json.loads(Path("docs/schemas/event-v4.json").read_text())
    assert schema == Event.model_json_schema()


def test_config_package_copy_is_synchronized() -> None:
    assert (
        Path("config/defaults.yaml").read_bytes()
        == Path("testforge/core/defaults.yaml").read_bytes()
    )
