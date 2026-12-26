"""Measured mutation snapshots; historical absence is represented by None."""

from typing import Self

from pydantic import Field, model_validator

from testforge.core.base import Contract
from testforge.mutation.runner import MutantResult
from testforge.mutation.scoring import Score, score


class MutationSnapshot(Contract):
    """One compatible mutant partition scoped to a recorded selected suite."""

    operator_policy_hash: str | None = None
    function_id: str
    function_source_hash: str
    backend: str = Field(min_length=1)
    backend_version: str = Field(min_length=1)
    source_hash: str
    selected_tests: list[str]
    selected_keys: list[str]
    results: list[MutantResult]
    final_pass: bool = False
    artifact: str | None = None

    @model_validator(mode="after")
    def partition(self) -> Self:
        keys = [row.mutant.mutant_key for row in self.results]
        if len(keys) != len(set(keys)) or set(keys) != set(self.selected_keys):
            raise ValueError("Mutation records must partition the selected set exactly")
        if len(self.selected_keys) != len(set(self.selected_keys)):
            raise ValueError("Duplicate selected mutant keys")
        if any(
            (row.backend, row.backend_version) != (self.backend, self.backend_version)
            for row in self.results
        ):
            raise ValueError("One backend and version required per snapshot")
        return self

    def scores(self) -> Score:
        return score([row.status for row in self.results])
