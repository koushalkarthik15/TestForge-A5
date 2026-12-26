"""Constructed evidence verifies classifier precedence; it is not live test evidence."""

import pytest

from testforge.analysis.scanner import index_source
from testforge.core.config import load_settings
from testforge.core.reasons import ReasonCode
from testforge.exec.classifier import classify
from testforge.exec.safety_gate import SafetyResult
from testforge.exec.sandbox import ExecutionResult
from testforge.exec.validity import ValidityResult


@pytest.mark.parametrize(
    "kind,module,phase,file,line,expected",
    [
        ("ModuleNotFoundError", "a", "collect", "a.py", 2, "IMPORT_ERROR_LOCAL"),
        ("ModuleNotFoundError", "external", "collect", "a.py", 2, "IMPORT_ERROR_THIRD_PARTY"),
        ("ImportError", "math", "collect", "generated/test_a.py", 2, "UNKNOWN"),
        ("FixtureLookupError", None, "setup", "generated/test_a.py", 2, "FIXTURE_ERROR"),
        ("RuntimeError", None, "collect", "generated/test_a.py", 2, "COLLECTION_ERROR"),
        ("ZeroDivisionError", None, "call", "a.py", 2, "SOURCE_EXCEPTION"),
        ("AssertionError", None, "call", "a.py", 2, "SOURCE_EXCEPTION"),
        ("AssertionError", None, "call", "generated/test_a.py", 2, "ASSERTION_MISMATCH"),
        ("ValueError", None, "call", "generated/test_a.py", 2, "UNKNOWN"),
        ("ValueError", None, "call", "a.py", 999, "UNKNOWN"),
    ],
)
def test_structured_category_precedence(
    kind: str, module: str | None, phase: str, file: str, line: int, expected: str
) -> None:
    function = index_source(
        "a.py", "def f(x):\n    a=x+1\n    b=a*2\n    return b\n", load_settings(), {}
    )[0]
    execution = ExecutionResult(
        command=["pytest"],
        returncode=1,
        timed_out=False,
        wall_seconds=0,
        stdout="",
        stderr="",
        protected_unchanged=True,
        failures=[
            {
                "exception_type": kind,
                "missing_module": module,
                "phase": phase,
                "message": "a.py:2 AssertionError (message text must not determine category)",
                "frames": [{"file": file, "line": line}],
            }
        ],
    )
    result = ValidityResult(valid=False, safety=SafetyResult(), executions=[execution])
    assert classify(result, function, {"a"}).category == expected


def test_syntax_flaky_and_timeout_precedence() -> None:
    function = index_source(
        "a.py", "def f(x):\n    a=x+1\n    b=a*2\n    return b\n", load_settings(), {}
    )[0]
    execution = ExecutionResult(
        command=["pytest"],
        returncode=-9,
        timed_out=True,
        wall_seconds=1,
        stdout="",
        stderr="",
        protected_unchanged=True,
    )
    result = ValidityResult(valid=False, safety=SafetyResult(), executions=[execution])
    assert classify(result, function, {"a"}).category == "TIMEOUT"
    result.reason = ReasonCode.REJECT_FLAKY
    assert classify(result, function, {"a"}).category == "FLAKY"
    result.safety = SafetyResult(blocked=True, reason=ReasonCode.SAFETY_BLOCK)
    assert classify(result, function, {"a"}).category == "SAFETY_BLOCK"
    result.safety.parses = False
    assert classify(result, function, {"a"}).category == "SYNTAX_ERROR"
