"""Ablations change one control at a time and keep production defaults untouched."""

from testforge.eval.measurement import conditions


def test_each_ablation_disables_exactly_one_feature() -> None:
    cases = conditions()
    control = cases["all_on"]
    assert all(control.values())
    for name in ("test_selection", "kill_matrix", "early_stop"):
        case = cases[name + "_off"]
        assert [key for key in control if control[key] != case[key]] == [name]
        assert case[name] is False


def test_resume_rejects_changed_configuration_and_duplicate_cases() -> None:
    import pytest

    from testforge.eval.measurement import validate_resume

    identity = {"image_id": "image", "effective_config": {"seed": 0}}
    row = {
        "function_id": "sample.py::boundary",
        "repeat_index": 0,
        "condition": "all_on",
        "features": conditions()["all_on"],
        "mutant_keys": ["key"],
    }
    report = {**identity, "rows": [row]}
    assert validate_resume(report, identity) == {("boundary", 0, "all_on")}
    with pytest.raises(ValueError, match="effective_config"):
        validate_resume(report, {**identity, "effective_config": {"seed": 1}})
    with pytest.raises(ValueError, match="Duplicate"):
        validate_resume({**report, "rows": [row, row]}, identity)
    with pytest.raises(ValueError, match="features"):
        validate_resume({**identity, "rows": [{**row, "features": {}}]}, identity)


def test_summary_requires_complete_pairs_and_preserves_exact_score() -> None:
    import pytest

    from testforge.eval.measurement import summarize_measurement

    rows = [
        dict(
            function_id="sample.py::boundary",
            repeat_index=0,
            condition=condition,
            mutant_keys=["m"],
            final_raw_score=1,
            total_wall_seconds=seconds,
            mutation_seconds=seconds / 2,
            iteration_wall_seconds=seconds / 3,
        )
        for condition, seconds in [
            ("all_on", 10),
            ("test_selection_off", 20),
            ("kill_matrix_off", 30),
            ("early_stop_off", 15),
        ]
    ]
    summary = summarize_measurement({"status": "completed", "rows": rows})
    assert summary["ablations"]["test_selection"]["paired_cases"] == 1
    assert summary["ablations"]["test_selection"]["median_off_on_wall_ratio"] == 2
    with pytest.raises(ValueError, match="Incomplete"):
        summarize_measurement({"status": "running", "rows": rows})
    with pytest.raises(ValueError, match="score"):
        summarize_measurement(
            {"status": "completed", "rows": [*rows[:-1], {**rows[-1], "final_raw_score": 0.5}]}
        )
