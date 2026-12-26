from testforge.analysis.baseline import FunctionCoverage
from testforge.analysis.scanner import index_source
from testforge.core.config import load_settings
from testforge.exec.sandbox import ExecutionResult
from testforge.gen.gain import coverage_gain


def test_gain_compares_owned_identities_and_does_not_count_existing_coverage() -> None:
    function = index_source(
        "a.py", "def f(x):\n    if x:\n        return 1\n    return 0\n", load_settings(), {}
    )[0]
    baseline = FunctionCoverage(covered_lines=[2, 3], covered_branches=[(2, 3)])
    execution = ExecutionResult(
        command=["pytest"],
        returncode=0,
        timed_out=False,
        wall_seconds=0,
        stdout="",
        stderr="",
        protected_unchanged=True,
        coverage={
            "files": {
                "a.py": {"executed_lines": [1, 2, 3, 4], "executed_branches": [[2, 3], [2, 4]]}
            }
        },
    )
    lines, branches = coverage_gain(function, baseline, execution)
    assert lines == [4] and branches == [(2, 4)]
    baseline.covered_lines += lines
    baseline.covered_branches += branches
    assert coverage_gain(function, baseline, execution) == ([], [])
