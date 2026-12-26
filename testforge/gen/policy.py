"""Deterministic TF acceptance support; source bugs are hypotheses, never verdicts."""

import ast
from collections.abc import Mapping
from difflib import SequenceMatcher
from typing import Literal

from testforge.analysis.risk import RankedRisk
from testforge.core.base import Contract
from testforge.mutation.scoring import Score


class Observation(Contract):
    attempt_id: str
    prompt_hash: str
    label: Literal["SPEC_GROUNDED", "CHARACTERISATION"]
    category: str
    inputs: str | None
    expected: str | None
    actuals: list[str]
    basis: str | None


def source_bug_hypothesis(observations: list[Observation]) -> list[Observation] | None:
    """Require two distinct prompts/attempts and stable measured actuals on each."""
    eligible = [
        o
        for o in observations
        if o.label == "SPEC_GROUNDED"
        and o.category == "ASSERTION_MISMATCH"
        and o.expected is not None
        and o.inputs is not None
        and o.basis
        and len(o.actuals) == 3
        and len(set(o.actuals)) == 1
    ]
    for i, first in enumerate(eligible):
        for second in eligible[i + 1 :]:
            if (
                first.attempt_id != second.attempt_id
                and first.prompt_hash != second.prompt_hash
                and first.expected == second.expected
                and first.inputs == second.inputs
                and first.actuals == second.actuals
            ):
                return [first, second]
    return None


def similarity(first: str, second: str) -> float:
    """Compare normalized AST token sequences rather than raw formatting/comments."""
    try:
        left, right = ast.dump(ast.parse(first)), ast.dump(ast.parse(second))
    except SyntaxError:
        return 0
    return SequenceMatcher(None, left, right, autojunk=False).ratio()


def plateau_count(previous: "Score", current: "Score", cycles: int) -> int:
    """Count only proven non-improvement; unresolved bounds cannot prove a plateau."""
    if current.upper is not None and previous.lower is not None and current.upper <= previous.lower:
        return cycles + 1
    return 0


def confirmed_kills(before: "Mapping[str,str]", after: "Mapping[str,str]") -> set[str]:
    """Unknown old results cannot establish causal gain for a candidate test."""
    return {
        key
        for key, status in after.items()
        if status in {"KILLED", "TIMEOUT"}
        and before.get(key) in {"SURVIVED", "SUSPECTED_EQUIVALENT", "NOT_COVERED"}
    }


def order_selection(
    ranked: list[RankedRisk], selected: list[str], method: Literal["TF", "TF-R"]
) -> list[str]:
    """Manual selection chooses the cohort, not an accidental processing priority."""
    available = {row.function_id for row in ranked}
    if not selected or len(selected) != len(set(selected)) or set(selected) - available:
        raise ValueError("Select unique eligible functions")
    if method == "TF":
        ordering = sorted(ranked, key=lambda row: (-row.risk, -row.coverage_gap, row.function_id))
    elif method == "TF-R":
        ordering = sorted(ranked, key=lambda row: (-row.coverage_gap, row.function_id))
    else:
        raise ValueError("Unknown ordering method")
    return [row.function_id for row in ordering if row.function_id in selected]
