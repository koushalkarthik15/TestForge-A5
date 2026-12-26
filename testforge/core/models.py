"""Versioned selected-function state and measured usage contracts."""

from enum import StrEnum
from typing import Annotated, Literal, Self

from pydantic import Field, model_validator

from testforge.analysis.baseline import FunctionCoverage
from testforge.analysis.risk import RankedRisk
from testforge.core.base import Contract
from testforge.core.reasons import ReasonCode
from testforge.gen.policy import Observation
from testforge.graph.state import AttemptRecord
from testforge.mutation.models import MutationSnapshot

NonNegativeInt = Annotated[int, Field(ge=0, strict=True)]
NonNegativeFloat = Annotated[float, Field(ge=0, allow_inf_nan=False)]
SourceHash = Annotated[str, Field(pattern=r"^[a-f0-9]{64}$")]


class FunctionStatus(StrEnum):
    """Processing statuses from specification section 6.2."""

    QUEUED = "QUEUED"
    RUNNING = "RUNNING"
    DONE_TARGET_MET = "DONE_TARGET_MET"
    DONE_PARTIAL = "DONE_PARTIAL"
    ESCALATED = "ESCALATED"
    SKIPPED = "SKIPPED"


class Counters(Contract):
    """Measured usage; these counters make no research claim."""

    llm_calls: NonNegativeInt = 0
    input_tokens: NonNegativeInt = 0
    output_tokens: NonNegativeInt = 0
    mutation_seconds: NonNegativeFloat = 0
    wall_seconds: NonNegativeFloat = 0


class FunctionState(Contract):
    """Selected function state with optional measured TF mutation evidence."""

    schema_v: Literal[5] = 5
    method: Literal["B", "C", "TF", "TF-R"] = "C"
    risk: RankedRisk | None = None
    baseline: FunctionCoverage | None = None
    baseline_test_statuses: dict[str, str] = Field(default_factory=dict)
    attempts: list[AttemptRecord] = Field(default_factory=list)
    phase: str = "writer"
    feedback: str = ""
    run_prior_calls: NonNegativeInt = 0
    run_prior_tokens: NonNegativeInt = 0
    network_calls: NonNegativeInt = 0
    replay_hits: NonNegativeInt = 0
    sampled_attempt_tokens_estimated: bool = False
    context_artifact: str | None = None
    mutation_status: Literal["unavailable", "measured"] = "unavailable"
    mutation_baseline: MutationSnapshot | None = None
    mutation_current: MutationSnapshot | None = None
    mutation_target: Annotated[float, Field(ge=0, le=1)] | None = None
    mutation_error_seen: bool = False
    plateau_cycles: NonNegativeInt = 0
    source_bug_observations: list[Observation] = Field(default_factory=list)
    function_id: Annotated[str, Field(min_length=1)]
    source_hash: SourceHash
    accepted_tests: list[str] = Field(default_factory=list)
    survivors: list[str] = Field(default_factory=list)
    status: FunctionStatus = FunctionStatus.QUEUED
    reason_code: ReasonCode | None = None
    counters: Counters = Field(default_factory=Counters)

    @model_validator(mode="after")
    def mutation_target_requires_evidence(self) -> Self:
        """Require exact final mutation evidence before declaring target success."""
        for measurement in (self.mutation_baseline, self.mutation_current):
            if measurement is not None and (
                measurement.function_id != self.function_id
                or measurement.function_source_hash != self.source_hash
            ):
                raise ValueError("Mutation evidence belongs to another function/source")
        if self.status == FunctionStatus.DONE_TARGET_MET:
            current = self.mutation_current
            raw = current.scores().raw if current is not None else None
            if (
                self.mutation_status != "measured"
                or current is None
                or not current.final_pass
                or self.mutation_target is None
                or raw is None
                or raw < self.mutation_target
            ):
                raise ValueError("Mutation target requires exact measured final evidence")
        return self
