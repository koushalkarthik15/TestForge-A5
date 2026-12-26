"""Central pure B/C and TF routing; final mutation validation belongs to finalization."""

from dataclasses import dataclass
from typing import Literal

from testforge.core.config import Settings
from testforge.core.models import FunctionState, FunctionStatus
from testforge.core.reasons import ReasonCode


@dataclass(frozen=True)
class Route:
    destination: Literal["writer", "validate", "autofix", "critic", "finish"]
    reason: ReasonCode | None = None


def route(state: FunctionState, settings: Settings) -> Route:
    """Keep success observational; every failing route carries the existing failure reason."""
    if (
        state.status in (FunctionStatus.ESCALATED, FunctionStatus.SKIPPED)
        or state.phase == "finish"
    ):
        return Route("finish", state.reason_code)
    if state.phase == "validate":
        return Route("validate")
    if state.phase == "writer":
        return Route("writer", state.reason_code)
    attempt = state.attempts[-1]
    if state.method in {"TF", "TF-R"} and attempt.valid:
        current = state.mutation_current
        if current is not None and current.scores().lower is not None:
            lower = current.scores().lower
            if lower is not None and lower >= settings.tau:
                return Route("finish", ReasonCode.STOP_MUTATION_TARGET_MET)
        if len(state.attempts) >= settings.max_attempts:
            return Route("finish", ReasonCode.ESCALATE_RETRY_CAP)
        if state.plateau_cycles >= settings.plateau_cycles:
            return Route("finish", ReasonCode.STOP_PLATEAU)
        return Route("critic", state.reason_code or ReasonCode.REJECT_NO_GAIN)
    if attempt.valid:
        return Route("finish")
    failure = attempt.failure
    if failure is None:
        return Route("finish", ReasonCode.REJECT_INVALID)
    if state.method == "B" or failure.category in {"FLAKY", "IMPORT_ERROR_THIRD_PARTY"}:
        return Route("finish", failure.reason)
    if len(state.attempts) >= settings.max_attempts:
        return Route("finish", ReasonCode.ESCALATE_RETRY_CAP)
    if attempt.writer is None:
        return Route("writer", failure.reason)
    if failure.category in {"SYNTAX_ERROR", "COLLECTION_ERROR", "IMPORT_ERROR_LOCAL"}:
        return Route("autofix" if not attempt.autofix_changes else "critic", failure.reason)
    if failure.category == "SAFETY_BLOCK":
        return Route("writer", failure.reason)
    return Route("critic", failure.reason)
