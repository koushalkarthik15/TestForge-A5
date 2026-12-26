"""Deterministic equal-weight R0 with tied percentile ranks and explicit raw factors."""

from math import isfinite
from typing import Literal

from pydantic import Field

from testforge.core.base import Contract
from testforge.core.config import Settings


class RawRisk(Contract):
    """Unscaled input features for one eligible function."""

    function_id: str
    churn_count: int = Field(ge=0)
    relative_churn: float = Field(ge=0, allow_inf_nan=False)
    complexity: int = Field(ge=1)
    coverage_gap: float = Field(ge=0, le=1, allow_inf_nan=False)
    churn_scope: Literal["function", "file"] = "function"
    churn_available: bool = True


class RankedRisk(RawRisk):
    """Raw factors, percentile factors and final R0 score for explanation."""

    ranks: dict[str, float]
    risk: float
    low_history: bool


def percentile_ranks(values: list[float]) -> list[float]:
    """Normalize average zero-based ranks to [0,1]; a singleton is neutral (0.5)."""
    if any(not isfinite(v) for v in values):
        raise ValueError("Risk features must be finite")
    if len(values) <= 1:
        return [0.5] * len(values)
    ordered = sorted(values)
    positions: dict[float, list[int]] = {}
    for i, value in enumerate(ordered):
        positions.setdefault(value, []).append(i)
    ranks = {v: sum(p) / len(p) / (len(values) - 1) for v, p in positions.items()}
    return [ranks[v] for v in values]


def rank_functions(
    values: list[RawRisk], commits_in_window: int, settings: Settings
) -> list[RankedRisk]:
    """Apply spec 5.3 R0; break ties by coverage gap then function identity."""
    fields = ["churn_count", "relative_churn", "complexity", "coverage_gap"]
    percentiles = {field: percentile_ranks([getattr(v, field) for v in values]) for field in fields}
    results = []
    for index, value in enumerate(values):
        ranks = {field: percentiles[field][index] for field in fields}
        ranks["churn_rank"] = (ranks["churn_count"] + ranks["relative_churn"]) / 2
        low = commits_in_window < settings.min_commits_for_churn or not value.churn_available
        parts = [ranks["complexity"], ranks["coverage_gap"]]
        if not low:
            parts.append(ranks["churn_rank"])
        results.append(
            RankedRisk(
                **value.model_dump(), ranks=ranks, risk=sum(parts) / len(parts), low_history=low
            )
        )
    return sorted(results, key=lambda r: (-r.risk, -r.coverage_gap, r.function_id))
