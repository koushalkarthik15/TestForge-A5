"""Version 4 event envelope from specification section 7.2."""

from enum import StrEnum
from typing import Annotated, Literal, Self

from pydantic import AwareDatetime, Field, model_validator

from testforge.core.base import Contract
from testforge.core.models import Counters, NonNegativeInt, SourceHash
from testforge.core.reasons import ReasonCode


class EventType(StrEnum):
    """Event vocabulary from specification section 7.3."""

    RUN_STARTED = "RUN_STARTED"
    BASELINE_COMPLETED = "BASELINE_COMPLETED"
    PREFLIGHT_OK = "PREFLIGHT_OK"
    FUNCTION_INDEXED = "FUNCTION_INDEXED"
    RISK_COMPUTED = "RISK_COMPUTED"
    TARGETS_SELECTED = "TARGETS_SELECTED"
    ATTEMPT_STARTED = "ATTEMPT_STARTED"
    LLM_CALL = "LLM_CALL"
    SAFETY_CHECKED = "SAFETY_CHECKED"
    TEST_EXECUTED = "TEST_EXECUTED"
    FAILURE_CLASSIFIED = "FAILURE_CLASSIFIED"
    AUTOFIX_APPLIED = "AUTOFIX_APPLIED"
    CRITIC_DIAGNOSED = "CRITIC_DIAGNOSED"
    VALIDITY_CHECKED = "VALIDITY_CHECKED"
    GAIN_MEASURED = "GAIN_MEASURED"
    TEST_ACCEPTED = "TEST_ACCEPTED"
    TEST_REJECTED = "TEST_REJECTED"
    MUTATION_CANARY_CHECKED = "MUTATION_CANARY_CHECKED"
    MUTATION_EARLY_STOP = "MUTATION_EARLY_STOP"
    MUTATION_COMPLETED = "MUTATION_COMPLETED"
    FUNCTION_FINISHED = "FUNCTION_FINISHED"
    ESCALATED = "ESCALATED"
    ASSUMPTION_VIOLATED = "ASSUMPTION_VIOLATED"
    INVARIANT_CHECKED = "INVARIANT_CHECKED"
    RUN_FINISHED = "RUN_FINISHED"


class Event(Contract):
    """Persisted envelope; every decision must carry a registered reason."""

    schema_v: Literal[4] = 4
    legacy_schema_v: Literal[1, 2, 3] | None = None
    mutation_backend: str | None = None
    mutation_backend_version: str | None = None
    run_id: Annotated[str, Field(min_length=1)]
    function_id: str | None = None
    attempt_id: str | None = None
    node: Annotated[str, Field(min_length=1)]
    event: EventType
    ts: AwareDatetime
    duration_ms: NonNegativeInt = 0
    config_hash: SourceHash
    tool_sha: Annotated[str, Field(min_length=1)]
    decision: str = ""
    reason_code: ReasonCode | None = None
    evidence: list[Annotated[str, Field(pattern=r"^artifact:[a-f0-9]{64}$")]] = Field(
        default_factory=list
    )
    counters: Counters = Field(default_factory=Counters)

    @model_validator(mode="after")
    def decision_has_reason(self) -> Self:
        """Reject decisions without a reason; observational events may omit one."""
        if bool(self.mutation_backend) != bool(self.mutation_backend_version):
            raise ValueError("Mutation backend and version must be paired")
        if (
            self.event == EventType.MUTATION_COMPLETED
            and self.legacy_schema_v is None
            and not self.mutation_backend
        ):
            raise ValueError("New mutation events require backend/version")
        if self.decision.strip() and self.reason_code is None:
            raise ValueError("A routing decision requires a reason code")
        return self
