"""Upgrade foundation states without rewriting historical input artifacts."""

from typing import Any

from testforge.core.models import FunctionState
from testforge.core.reasons import MUTATION_CONTROL_REASONS


def read_function_state(
    data: dict[str, Any], *, legacy_version: int | None = None
) -> FunctionState:
    """Versions 1/2 were unversioned foundation formats; require explicit version context."""
    version = data.get("schema_v", legacy_version)
    if type(version) is not int or version not in (1, 2, 3, 4, 5):
        raise ValueError("Unsupported or unspecified function-state version")
    old_fields = {
        "function_id",
        "source_hash",
        "accepted_tests",
        "survivors",
        "status",
        "reason_code",
        "counters",
        "schema_v",
    }
    if version in (1, 2) and set(data) - old_fields:
        raise ValueError("Unexpected fields in historical foundation state")
    if version == 1 and data.get("reason_code") == "SAFETY_WARN":
        raise ValueError("SAFETY_WARN did not exist in state v1")
    if version < 4 and data.get("reason_code") in MUTATION_CONTROL_REASONS:
        raise ValueError("Mutation control vocabulary was not defined before function-state v4")
    if version < 5 and (
        data.get("method", "C") not in {"B", "C"}
        or data.get("mutation_status", "unavailable") != "unavailable"
    ):
        raise ValueError("TF and measured mutation state require schema v5")
    if version < 5 and any(
        data.get(key) is not None
        for key in ("mutation_current", "mutation_baseline", "mutation_target")
    ):
        raise ValueError("Measured mutation state did not exist before v5")
    return FunctionState.model_validate({**data, "schema_v": 5})
