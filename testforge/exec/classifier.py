"""Deterministic failure classification from structured pytest evidence."""

from typing import Any

from pydantic import Field

from testforge.analysis.scanner import FunctionRef
from testforge.core.base import Contract
from testforge.core.reasons import ReasonCode
from testforge.exec.validity import ValidityResult


class FailureEvidence(Contract):
    category: str
    reason: ReasonCode
    exception_type: str | None = None
    message: str = ""
    missing_module: str | None = None
    frames: list[dict[str, Any]] = Field(default_factory=list)
    traceback: str = ""
    expected: str | None = None
    actual: str | None = None
    inputs: str | None = None


def classify(
    result: ValidityResult, function: FunctionRef, local_modules: set[str]
) -> FailureEvidence:
    """Apply syntax/safety/flaky/timeouts before exception type and selected target frames."""
    if not result.safety.parses:
        return FailureEvidence(category="SYNTAX_ERROR", reason=ReasonCode.FAIL_SYNTAX)
    if result.safety.blocked:
        return FailureEvidence(
            category="SAFETY_BLOCK",
            reason=ReasonCode.SAFETY_BLOCK,
            message="; ".join(result.safety.violations),
        )
    if result.reason == ReasonCode.REJECT_FLAKY:
        return FailureEvidence(category="FLAKY", reason=ReasonCode.REJECT_FLAKY)
    executions = ([result.collection] if result.collection else []) + result.executions
    if any(r.timed_out for r in executions):
        return FailureEvidence(category="TIMEOUT", reason=ReasonCode.FAIL_TIMEOUT)
    errors = [error for execution in executions for error in execution.failures]
    data = errors[0] if errors else {}
    kind = data.get("exception_type")
    fields = {
        key: data[key]
        for key in (
            "exception_type",
            "message",
            "missing_module",
            "frames",
            "traceback",
            "expected",
            "actual",
            "inputs",
        )
        if key in data
    }
    if kind in ("ModuleNotFoundError", "ImportError"):
        module = data.get("missing_module")
        local = isinstance(module, str) and module.split(".")[0] in local_modules
        if kind == "ImportError" and not local:
            # A missing symbol from an installed/builtin module is not evidence that
            # a third-party package is absent. Preserve uncertainty rather than escalate.
            return FailureEvidence(category="UNKNOWN", reason=ReasonCode.FAIL_UNKNOWN, **fields)
        return FailureEvidence(
            category="IMPORT_ERROR_LOCAL" if local else "IMPORT_ERROR_THIRD_PARTY",
            reason=ReasonCode.FAIL_IMPORT_LOCAL if local else ReasonCode.FAIL_IMPORT_THIRD_PARTY,
            **fields,
        )
    if kind == "FixtureLookupError":
        return FailureEvidence(category="FIXTURE_ERROR", reason=ReasonCode.FAIL_FIXTURE, **fields)
    if data.get("phase") == "collect" or any(r.collection_errors for r in executions):
        return FailureEvidence(
            category="COLLECTION_ERROR", reason=ReasonCode.FAIL_COLLECTION, **fields
        )
    source_frame = any(
        f.get("file") == function.file_path
        and function.start_line <= f.get("line", 0) <= function.end_line
        for f in data.get("frames", [])
    )
    if source_frame:
        return FailureEvidence(
            category="SOURCE_EXCEPTION", reason=ReasonCode.FAIL_SOURCE_EXCEPTION, **fields
        )
    if kind == "AssertionError":
        return FailureEvidence(
            category="ASSERTION_MISMATCH", reason=ReasonCode.FAIL_ASSERTION_MISMATCH, **fields
        )
    return FailureEvidence(category="UNKNOWN", reason=ReasonCode.FAIL_UNKNOWN, **fields)
