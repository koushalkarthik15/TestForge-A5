"""TestForge scores, including N/A and honest partial-result bounds."""

from collections import Counter
from collections.abc import Sequence
from dataclasses import dataclass


@dataclass(frozen=True)
class Score:
    """Scores are selected-tests-only; UNRUN prevents an exact score."""

    raw: float | None
    adjusted: float | None
    lower: float | None
    upper: float | None
    errors: int
    counts: dict[str, int]


def score(statuses: Sequence[str]) -> Score:
    """Suspected equivalents remain raw survivors; zero denominator is N/A."""
    counts = Counter(statuses)
    killed = counts["KILLED"] + counts["TIMEOUT"]
    survived = counts["SURVIVED"] + counts["SUSPECTED_EQUIVALENT"]
    denominator = killed + survived
    pending = counts["UNRUN"]
    adjusted_denominator = denominator - counts["SUSPECTED_EQUIVALENT"]
    bound_denominator = denominator + pending
    return Score(
        raw=killed / denominator if denominator and not pending else None,
        adjusted=killed / adjusted_denominator if adjusted_denominator and not pending else None,
        lower=killed / bound_denominator if bound_denominator else None,
        upper=(killed + pending) / bound_denominator if bound_denominator else None,
        errors=counts["ERROR"],
        counts=dict(counts),
    )
