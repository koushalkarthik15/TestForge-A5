"""Evaluation cohorts and shared budgets are explicit before any execution."""

import pytest
from pydantic import ValidationError

from testforge.eval.protocol import EvaluationProtocol


def protocol(**changes):
    return EvaluationProtocol.model_validate(
        {
            "function_ids": ["src/humanize/number.py::ordinal"],
            "repeats": 3,
            "provider": "groq",
            "model": "model",
            "max_total_tokens": 12000,
            **changes,
        }
    )


def test_shared_token_budget_and_unique_cohort_are_required() -> None:
    assert protocol().methods == ["A", "B", "C", "TF", "TF-R"]
    for changes in (
        {"max_total_tokens": None},
        {"max_total_tokens": 0},
        {"function_ids": ["f", "f"]},
        {"function_ids": []},
    ):
        with pytest.raises(ValidationError):
            protocol(**changes)


def test_repeat_indices_and_incomplete_method_sets_are_explicit() -> None:
    assert protocol(repeats=1, methods=["A", "B"]).repeats == 1
    with pytest.raises(ValidationError):
        protocol(methods=["A", "A"])
