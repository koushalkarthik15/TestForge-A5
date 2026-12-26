"""Read historical event envelopes without rewriting source artifacts."""

from typing import Any

from testforge.core.events import Event
from testforge.core.reasons import MUTATION_CONTROL_REASONS


def read_event(data: dict[str, Any]) -> Event:
    """Read v1/v2/v3/v4 envelopes as v4, preserving historical metadata absence."""
    version = data.get("schema_v")
    if type(version) is not int or version not in (1, 2, 3, 4):
        raise ValueError("Unsupported event schema version")
    if version == 1 and data.get("reason_code") == "SAFETY_WARN":
        raise ValueError("SAFETY_WARN was not defined in schema v1")
    if version < 3 and (
        data.get("reason_code") in MUTATION_CONTROL_REASONS
        or data.get("event") in {"MUTATION_CANARY_CHECKED", "MUTATION_EARLY_STOP"}
    ):
        raise ValueError("Mutation control vocabulary was not defined before event v3")
    if version < 4:
        if any(
            key in data
            for key in ("mutation_backend", "mutation_backend_version", "legacy_schema_v")
        ):
            raise ValueError("Unexpected metadata in historical event")
        return Event.model_validate({**data, "schema_v": 4, "legacy_schema_v": version})
    return Event.model_validate(data)
