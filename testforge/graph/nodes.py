"""Pure state updates used around effectful Writer/execution/Critic boundaries."""

from testforge.core.models import FunctionState, FunctionStatus
from testforge.core.reasons import ReasonCode
from testforge.gen.contracts import WriterResponse, test_label
from testforge.graph.state import AttemptRecord


def writer_update(
    state: FunctionState, output: WriterResponse | None, attempt_id: str
) -> FunctionState:
    """Append one bounded attempt; no provider or filesystem access."""
    updated = state.model_copy(deep=True)
    updated.status = FunctionStatus.RUNNING
    updated.attempts.append(
        AttemptRecord(
            attempt_id=attempt_id,
            number=len(updated.attempts) + 1,
            writer=output,
            label=test_label(output) if output else "CHARACTERISATION",
        )
    )
    updated.phase = "validate" if output else "routed"
    return updated


def finish_update(state: FunctionState, reason: ReasonCode | None = None) -> FunctionState:
    """Selected functions finish partial; Day 2 can never claim mutation target met."""
    updated = state.model_copy(deep=True)
    updated.phase = "finish"
    if updated.status not in (FunctionStatus.ESCALATED, FunctionStatus.SKIPPED):
        updated.status = FunctionStatus.DONE_PARTIAL
    if reason is not None:
        updated.reason_code = reason
    return updated
