"""Pure metric derivation; unknown historical evidence never becomes a zero rate."""

from dataclasses import dataclass
from typing import Any

from testforge.core.base import Contract
from testforge.core.models import FunctionState, FunctionStatus


class Metric(Contract):
    schema_v: int = 1
    value: float | None
    numerator: float | None = None
    denominator: float | None = None
    reason: str | None = None
    provenance: str = "final_function_state"


def ratio(numerator: float | None, denominator: float | None) -> Metric:
    """An observed zero and an absent measurement have different meanings."""
    reason = (
        "missing_evidence"
        if numerator is None or denominator is None
        else "zero_denominator"
        if denominator == 0
        else None
    )
    return Metric(
        value=numerator / denominator
        if reason is None and numerator is not None and denominator is not None
        else None,
        numerator=numerator,
        denominator=denominator,
        reason=reason,
    )


def measured(value: float | None, reason: str = "missing_evidence") -> Metric:
    return Metric(value=value, reason=reason if value is None else None)


@dataclass(frozen=True)
class DerivedMetrics:
    functions: dict[str, dict[str, Metric]]
    run: dict[str, Metric]


@dataclass(frozen=True)
class RepairEvidence:
    failed: set[str]
    valid: set[str]
    parents: dict[str, str | None]
    autofix_fixed: set[str]

    def fixed(self) -> set[str]:
        """Only an explicit path to a measured valid descendant proves repair."""
        fixed = self.autofix_fixed & self.failed & self.valid
        for identity in self.valid:
            visited = {identity}
            parent = self.parents.get(identity)
            while parent is not None:
                if parent in visited:
                    raise ValueError("Cyclic repair lineage")
                visited.add(parent)
                if parent in self.failed:
                    fixed.add(parent)
                parent = self.parents.get(parent)
        return fixed


def derive_metrics(
    states: list[FunctionState], *, repair: RepairEvidence | None = None
) -> DerivedMetrics:
    """Count each decoded Writer candidate once, independently of validity reruns.

    Cross-attempt repair lineage is absent in v5 states, so a later valid candidate
    is not assumed to repair a prior failure. Aggregate rates pool counts; mutation
    score deltas are intentionally left per-function rather than averaging unlike sets.
    """
    functions: dict[str, dict[str, Metric]] = {}
    candidates = valid = accepted = characterisation = tried = first = escalated = 0
    flaky = 0
    for state in states:
        attempts = [a for a in state.attempts if a.writer is not None]
        kept = [a for a in attempts if a.kept]
        candidates += len(attempts)
        valid += sum(a.valid for a in attempts)
        accepted += len(kept)
        characterisation += sum(a.label == "CHARACTERISATION" for a in kept)
        tried += bool(state.attempts)
        first += any(a.number == 1 and a.valid for a in attempts)
        escalated += bool(state.attempts and state.status == FunctionStatus.ESCALATED)
        flaky += sum(a.failure is not None and a.failure.category == "FLAKY" for a in attempts)
        values = {
            "valid_test_rate": ratio(sum(a.valid for a in attempts), len(attempts)),
            "attempts_to_accept": measured(min((a.number for a in kept), default=None)),
        }
        for name in (
            "llm_calls",
            "input_tokens",
            "output_tokens",
            "mutation_seconds",
            "wall_seconds",
        ):
            values[name] = measured(
                getattr(state.counters, name)
                if "counters" in state.model_fields_set and name in state.counters.model_fields_set
                else None
            )
        baseline = state.baseline
        if baseline is not None and baseline.available:
            line_total = len(set(baseline.covered_lines) | set(baseline.missing_lines))
            branch_total = len(set(baseline.covered_branches) | set(baseline.missing_branches))
            new_lines = {line for a in kept for line in a.new_lines} & set(baseline.missing_lines)
            new_branches = {branch for a in kept for branch in a.new_branches} & set(
                baseline.missing_branches
            )
            values["coverage_line_delta"] = ratio(len(new_lines), line_total)
            values["coverage_branch_delta"] = ratio(len(new_branches), branch_total)
            values["coverage_delta"] = ratio(
                len(new_lines) + len(new_branches), line_total + branch_total
            )
        else:
            for name in ("coverage_line_delta", "coverage_branch_delta", "coverage_delta"):
                values[name] = measured(None)
        before, after = state.mutation_baseline, state.mutation_current
        compatible = bool(
            before
            and after
            and before.operator_policy_hash
            and (
                before.backend,
                before.backend_version,
                before.source_hash,
                before.operator_policy_hash,
                sorted(before.selected_keys),
            )
            == (
                after.backend,
                after.backend_version,
                after.source_hash,
                after.operator_policy_hash,
                sorted(after.selected_keys),
            )
        )
        for name, attribute in (
            ("mutation_score_delta", "raw"),
            ("adjusted_score_delta", "adjusted"),
        ):
            left = getattr(before.scores(), attribute) if before else None
            right = getattr(after.scores(), attribute) if after else None
            values[name] = measured(
                right - left if compatible and left is not None and right is not None else None,
                "missing_or_incompatible_mutation_evidence",
            )
        functions[state.function_id] = values
    totals = {
        name: measured(
            sum(getattr(s.counters, name) for s in states)
            if all(
                "counters" in s.model_fields_set and name in s.counters.model_fields_set
                for s in states
            )
            else None
        )
        for name in (
            "llm_calls",
            "input_tokens",
            "output_tokens",
            "mutation_seconds",
            "wall_seconds",
        )
    }
    totals.update(
        {
            "valid_test_rate": ratio(valid, candidates),
            "first_pass_rate": ratio(first, tried),
            "escalation_rate": ratio(escalated, tried),
            "flaky_reject_rate": ratio(flaky, candidates),
            "characterisation_share": ratio(characterisation, accepted),
            "tokens_per_accepted_test": ratio(
                sum(s.counters.input_tokens + s.counters.output_tokens for s in states), accepted
            ),
            "repair_success_rate": measured(None, "missing_repair_lineage"),
            "deterministic_resolution_ratio": measured(None, "missing_repair_lineage"),
            "mutation_cache_hit_rate": measured(None, "missing_request_counts"),
        }
    )
    if any("attempts" not in state.model_fields_set for state in states):
        for name in (
            "valid_test_rate",
            "first_pass_rate",
            "escalation_rate",
            "flaky_reject_rate",
            "characterisation_share",
        ):
            totals[name] = ratio(None, None)
    if any("counters" not in state.model_fields_set for state in states):
        totals["tokens_per_accepted_test"] = ratio(None, accepted)
    if repair is not None:
        candidate_ids = {a.attempt_id for state in states for a in state.attempts if a.writer}
        failed_ids = repair.failed & candidate_ids
        fixed_ids = repair.fixed() & failed_ids
        totals["repair_success_rate"] = ratio(len(fixed_ids), len(failed_ids))
        totals["deterministic_resolution_ratio"] = ratio(
            len(repair.autofix_fixed & fixed_ids), len(fixed_ids)
        )
    for name in ("coverage_line_delta", "coverage_branch_delta", "coverage_delta"):
        parts = [values[name] for values in functions.values()]
        totals[name] = (
            ratio(sum(p.numerator or 0 for p in parts), sum(p.denominator or 0 for p in parts))
            if all(p.numerator is not None and p.denominator is not None for p in parts)
            else measured(None)
        )
    for name in ("mutation_score_delta", "adjusted_score_delta"):
        parts = [values[name] for values in functions.values()]
        totals[name] = (
            ratio(sum(p.value or 0 for p in parts), len(parts))
            if all(p.value is not None for p in parts)
            else measured(None)
        )
        totals[name].provenance = "unweighted mean of compatible selected-function deltas"
    return DerivedMetrics(functions=functions, run=totals)


def mutation_health_views(
    health: dict[str, Any],
) -> tuple[dict[str, Any], dict[str, Any]]:
    """Observed work-item averages include retries, never inferred selected-cap work."""
    views = {}
    seconds = 0.0
    count = 0
    complete = True
    for identity, raw in health.items():
        row = dict(raw)
        duration, work = row.get("mutation_seconds"), row.get("native_work_items")
        row["execution_seconds"] = duration
        row["seconds_per_mutant"] = None
        row["seconds_per_mutant_scope"] = "observed native work items; durations include retries"
        if isinstance(duration, int | float) and isinstance(work, int) and work >= 0:
            row["seconds_per_mutant"] = duration / work if work else None
            seconds += duration
            count += work
        elif row.get("set_requests") != 0:
            complete = False
        views[identity] = row
    return views, {
        "seconds_per_mutant": seconds / count if complete and count else None,
        "execution_seconds": seconds if complete else None,
        "native_work_items": count if complete else None,
        "scope": "pooled observed native work items; durations include retries",
    }
