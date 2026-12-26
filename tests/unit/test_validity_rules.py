from pathlib import Path
from unittest.mock import patch

from testforge.core.config import load_settings
from testforge.core.reasons import ReasonCode
from testforge.exec.sandbox import ExecutionResult
from testforge.exec.validity import validate_candidate


def execution(code: int, **changes: object) -> ExecutionResult:
    return ExecutionResult.model_validate(
        dict(
            command=["pytest"],
            returncode=code,
            timed_out=False,
            wall_seconds=0.01,
            stdout="",
            stderr="",
            protected_unchanged=True,
            tests={"generated/test_a.py::test_a": "passed" if code == 0 else "failed"},
            **changes,
        )
    )


def test_mixed_pass_and_failure_is_flaky_not_valid() -> None:
    with patch(
        "testforge.exec.validity.run_tests",
        side_effect=[execution(0), execution(0), execution(1), execution(0)],
    ):
        result = validate_candidate(
            Path("/unused"), "def test_a():\n    assert True\n", "test_a.py", load_settings()
        )
    assert not result.valid
    assert result.reason == ReasonCode.REJECT_FLAKY
    assert len(result.executions) == 3


def test_three_consistent_failures_are_invalid_not_flaky() -> None:
    with patch(
        "testforge.exec.validity.run_tests", side_effect=[execution(0)] + [execution(1)] * 3
    ):
        result = validate_candidate(
            Path("/unused"), "def test_a():\n    assert False\n", "test_a.py", load_settings()
        )
    assert result.reason == ReasonCode.REJECT_INVALID


def test_safety_block_never_reaches_execution() -> None:
    with patch("testforge.exec.validity.run_tests") as runner:
        result = validate_candidate(Path("/unused"), "import socket", "test_a.py", load_settings())
    runner.assert_not_called()
    assert result.reason == ReasonCode.SAFETY_BLOCK
