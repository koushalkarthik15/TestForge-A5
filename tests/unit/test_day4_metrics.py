"""Derived rates retain denominators and never turn absent observations into success."""

from testforge.core.models import FunctionState
from testforge.gen.contracts import WriterResponse
from testforge.graph.state import AttemptRecord
from testforge.store.metrics import derive_metrics, ratio


def candidate(number: int, *, valid: bool, kept: bool = False) -> AttemptRecord:
    return AttemptRecord(
        attempt_id=f"f:{number}",
        number=number,
        valid=valid,
        kept=kept,
        writer=WriterResponse(test_code="def test_f():\n    assert True", assertions=[]),
    )


def test_zero_denominator_and_missing_evidence_are_distinct() -> None:
    assert ratio(0, 0).value is None
    assert ratio(0, 0).reason == "zero_denominator"
    assert ratio(None, 3).reason == "missing_evidence"
    assert ratio(0, 3).value == 0


def test_candidates_are_counted_once_not_per_validity_execution() -> None:
    state = FunctionState(
        function_id="f",
        source_hash="a" * 64,
        attempts=[candidate(1, valid=False), candidate(2, valid=True, kept=True)],
        accepted_tests=["generated/test_f.py"],
    )
    metrics = derive_metrics([state])
    rate = metrics.run["valid_test_rate"]
    assert (rate.numerator, rate.denominator, rate.value) == (1, 2, 0.5)
    assert metrics.run["first_pass_rate"].value == 0
    assert metrics.functions["f"]["attempts_to_accept"].value == 2
    assert metrics.run["characterisation_share"].value == 1
    assert metrics.run["repair_success_rate"].value is None
    assert metrics.run["repair_success_rate"].reason == "missing_repair_lineage"


def test_no_writer_response_is_not_a_candidate_but_function_was_tried() -> None:
    state = FunctionState(
        function_id="f", source_hash="a" * 64, attempts=[AttemptRecord(attempt_id="f:1", number=1)]
    )
    metrics = derive_metrics([state])
    assert metrics.run["valid_test_rate"].denominator == 0
    assert metrics.run["first_pass_rate"].denominator == 1
    assert metrics.functions["f"]["attempts_to_accept"].value is None


def test_counters_are_final_state_totals_not_summed_event_snapshots() -> None:
    state = FunctionState(
        function_id="f",
        source_hash="a" * 64,
        counters={"llm_calls": 2, "input_tokens": 10, "output_tokens": 5},
    )
    metrics = derive_metrics([state])
    assert metrics.run["llm_calls"].value == 2
    assert metrics.run["input_tokens"].value == 10
    assert metrics.run["tokens_per_accepted_test"].value is None


def test_missing_first_writer_cannot_be_claimed_as_first_pass() -> None:
    state = FunctionState(
        function_id="f",
        source_hash="a" * 64,
        attempts=[AttemptRecord(attempt_id="f:1", number=1), candidate(2, valid=True)],
    )
    assert derive_metrics([state]).run["first_pass_rate"].value == 0


def test_absent_historical_counters_do_not_become_measured_zero() -> None:
    state = FunctionState(function_id="f", source_hash="a" * 64)
    metrics = derive_metrics([state])
    assert metrics.run["llm_calls"].value is None
    assert metrics.run["valid_test_rate"].value is None
    assert metrics.run["valid_test_rate"].reason == "missing_evidence"


def test_coverage_delta_uses_unique_observed_lines_and_branches() -> None:
    from testforge.analysis.baseline import FunctionCoverage

    attempt = candidate(1, valid=True, kept=True)
    attempt.new_lines = [3, 4, 4]
    attempt.new_branches = [(2, 4)]
    state = FunctionState(
        function_id="f",
        source_hash="a" * 64,
        attempts=[attempt],
        baseline=FunctionCoverage(
            covered_lines=[2],
            missing_lines=[3, 4],
            covered_branches=[(2, 3)],
            missing_branches=[(2, 4)],
        ),
    )
    result = derive_metrics([state])
    assert result.functions["f"]["coverage_line_delta"].value == 2 / 3
    assert result.functions["f"]["coverage_branch_delta"].value == 0.5
    assert result.functions["f"]["coverage_delta"].value == 3 / 5


def test_repair_rates_follow_explicit_lineage_not_a_later_unrelated_valid_test() -> None:
    from testforge.store.metrics import RepairEvidence

    state = FunctionState(
        function_id="f",
        source_hash="a" * 64,
        attempts=[candidate(1, valid=False), candidate(2, valid=False), candidate(3, valid=True)],
    )
    evidence = RepairEvidence(
        failed={"f:1", "f:2"},
        valid={"f:3"},
        parents={"f:1": None, "f:2": "f:1", "f:3": "f:2"},
        autofix_fixed=set(),
    )
    result = derive_metrics([state], repair=evidence)
    assert result.run["repair_success_rate"].value == 1
    assert result.run["deterministic_resolution_ratio"].value == 0
    unrelated = RepairEvidence(
        failed={"f:1", "f:2"},
        valid={"f:3"},
        parents={"f:1": None, "f:2": None, "f:3": None},
        autofix_fixed=set(),
    )
    assert derive_metrics([state], repair=unrelated).run["repair_success_rate"].value == 0
