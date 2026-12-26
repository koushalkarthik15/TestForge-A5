"""Accepted tests can cover functions other than their generation target."""

from testforge.store.coverage import cumulative_coverage


def test_cumulative_view_uses_original_baseline_and_cross_function_observations() -> None:
    baseline = {
        "f": {
            "available": True,
            "covered_lines": [1],
            "missing_lines": [2],
            "covered_branches": [],
            "missing_branches": [],
        }
    }
    functions = [{"function_id": "f", "file_path": "a.py"}]
    executions = [{"coverage": {"files": {"a.py": {"executed_lines": [2, 99]}}}}]
    view = cumulative_coverage(baseline, functions, executions)["f"]
    assert view["before"]["line_fraction"] == 0.5
    assert view["after"]["line_fraction"] == 1
    assert view["after"]["covered_lines"] == [1, 2]
    assert "observed union" in view["scope"]
