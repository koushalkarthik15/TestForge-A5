"""Conservative source hypotheses and repeat detection are deterministic."""

from testforge.gen.policy import Observation, similarity, source_bug_hypothesis


def test_source_hypothesis_requires_all_four_conditions() -> None:
    first = Observation(
        attempt_id="1",
        prompt_hash="a",
        label="SPEC_GROUNDED",
        category="ASSERTION_MISMATCH",
        inputs="[1]",
        expected="2",
        actuals=["1", "1", "1"],
        basis="docstring",
    )
    second = first.model_copy(update={"attempt_id": "2", "prompt_hash": "b"})
    assert source_bug_hypothesis([first, second]) is not None
    assert source_bug_hypothesis([first, first]) is None
    assert (
        source_bug_hypothesis([first, second.model_copy(update={"actuals": ["1", "2", "1"]})])
        is None
    )
    assert (
        source_bug_hypothesis([first, second.model_copy(update={"label": "CHARACTERISATION"})])
        is None
    )
    assert source_bug_hypothesis([first, second.model_copy(update={"expected": None})]) is None


def test_repetition_ignores_comments_but_not_assertion_values() -> None:
    assert (
        similarity("def test_f():\n    assert 1 == 1 # x\n", "def test_f():\n    assert 1 == 1\n")
        == 1
    )
    assert similarity("assert f() == 1", "assert f() == 2") < 1


def test_plateau_needs_proven_non_improvement_not_unknown_bounds() -> None:
    from testforge.gen.policy import plateau_count
    from testforge.mutation.scoring import score

    previous = score(["KILLED", "SURVIVED"])
    assert plateau_count(previous, score(["KILLED", "SURVIVED"]), 0) == 1
    assert plateau_count(previous, score(["KILLED", "KILLED"]), 1) == 0
    assert plateau_count(previous, score(["SURVIVED", "UNRUN"]), 1) == 2
    assert plateau_count(previous, score(["KILLED", "UNRUN"]), 1) == 0


def test_unknown_prior_results_do_not_become_claimed_marginal_kills() -> None:
    from testforge.gen.policy import confirmed_kills

    before = {"known": "SURVIVED", "pending": "UNRUN", "broken": "ERROR", "new_line": "NOT_COVERED"}
    after = {key: "KILLED" for key in before}
    assert confirmed_kills(before, after) == {"known", "new_line"}


def test_manual_target_selection_still_uses_method_order_before_budgets() -> None:
    from testforge.analysis.risk import RankedRisk
    from testforge.gen.policy import order_selection

    def ranked(identity: str, risk: float, gap: float) -> RankedRisk:
        return RankedRisk(
            function_id=identity,
            churn_count=0,
            relative_churn=0,
            complexity=1,
            coverage_gap=gap,
            ranks={},
            risk=risk,
            low_history=True,
        )

    values = [ranked("a.py::a", 0.9, 0.1), ranked("a.py::b", 0.8, 0.9)]
    selected = ["a.py::b", "a.py::a"]
    assert order_selection(values, selected, "TF") == ["a.py::a", "a.py::b"]
    assert order_selection(values, selected, "TF-R") == ["a.py::b", "a.py::a"]
