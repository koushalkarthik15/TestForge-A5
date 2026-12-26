"""Bound measured generation feedback through the existing context boundary."""

import json
from typing import Any


def measured_feedback(function: Any, state: Any, coverage: Any) -> str:
    """Include owned coverage and recent candidate outcomes without guessing measurements."""
    owned = set(function.owned_lines)
    evidence: dict[str, Any] = {"coverage": {"status": "unavailable"}}
    if coverage is not None and coverage.available:
        evidence["coverage"] = {
            "status": "measured",
            "missing_owned_lines": [line for line in coverage.missing_lines if line in owned][:40],
            "missing_owned_branches": [
                branch for branch in coverage.missing_branches if branch[0] in owned
            ][:40],
            "scope": "Current accepted-suite measurement",
        }
    evidence["recent_candidates"] = [
        {
            "attempt_id": attempt.attempt_id,
            "valid": attempt.valid,
            "kept": attempt.kept,
            "failure_category": attempt.failure.category if attempt.failure else None,
        }
        for attempt in state.attempts[-3:]
    ]
    evidence["accepted_test_count"] = len(state.accepted_tests)
    return "MEASURED FEEDBACK\n" + json.dumps(evidence, sort_keys=True)
