"""Collection and repeated execution checks, without mutation-based acceptance."""

from pathlib import Path

from pydantic import Field

from testforge.core.base import Contract
from testforge.core.config import Settings
from testforge.core.reasons import ReasonCode
from testforge.exec.safety_gate import SafetyResult, check_safety
from testforge.exec.sandbox import ExecutionResult, TestExecutor, run_tests


class ValidityResult(Contract):
    """Separate test validity from coverage gain, acceptance and source correctness."""

    valid: bool
    safety: SafetyResult
    collection_ok: bool = False
    collection: ExecutionResult | None = None
    executions: list[ExecutionResult] = Field(default_factory=list)
    reason: ReasonCode | None = None


def validate_candidate(
    root: Path,
    source: str,
    filename: str,
    settings: Settings,
    *,
    executor: TestExecutor | None = None,
) -> ValidityResult:
    """Reject invalid/flaky candidates; run only in labelled disposable dev copies."""
    execute = executor or run_tests
    safety = check_safety(source)
    if safety.blocked:
        return ValidityResult(valid=False, safety=safety, reason=safety.reason)
    path = f"generated/{filename}"
    collection = execute(
        root,
        [path],
        settings.test_timeout_s,
        candidate=(filename, source),
        collect_only=True,
        settings=settings,
    )
    collection_ok = (
        collection.returncode == 0
        and not collection.timed_out
        and collection.protected_unchanged
        and not collection.writes_blocked
    )
    if not collection_ok:
        return ValidityResult(
            valid=False, safety=safety, collection=collection, reason=ReasonCode.REJECT_INVALID
        )
    executions = [
        execute(
            root, [path], settings.test_timeout_s, candidate=(filename, source), settings=settings
        )
        for _ in range(settings.validity_reruns)
    ]
    outcomes = [
        r.returncode == 0
        and bool(r.tests)
        and not r.timed_out
        and r.protected_unchanged
        and not r.writes_blocked
        for r in executions
    ]
    valid = all(outcomes)
    flaky = any(outcomes) and not valid
    return ValidityResult(
        valid=valid,
        safety=safety,
        collection_ok=True,
        collection=collection,
        executions=executions,
        reason=None if valid else ReasonCode.REJECT_FLAKY if flaky else ReasonCode.REJECT_INVALID,
    )
