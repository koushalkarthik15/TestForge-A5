"""Day 2 attempt records used by the single authoritative FunctionState."""

from typing import Literal

from pydantic import Field

from testforge.core.base import Contract
from testforge.exec.classifier import FailureEvidence
from testforge.gen.contracts import CriticResponse, WriterResponse


class AttemptRecord(Contract):
    attempt_id: str
    generated_path: str | None = None
    prompt_hash: str | None = None
    new_mutants: list[str] = Field(default_factory=list)
    number: int
    writer: WriterResponse | None = None
    label: Literal["SPEC_GROUNDED", "CHARACTERISATION"] = "CHARACTERISATION"
    valid: bool = False
    validity_artifact: str | None = None
    failure: FailureEvidence | None = None
    critic: CriticResponse | None = None
    autofix_changes: list[str] = Field(default_factory=list)
    kept: bool = False
    new_lines: list[int] = Field(default_factory=list)
    new_branches: list[tuple[int, int]] = Field(default_factory=list)
