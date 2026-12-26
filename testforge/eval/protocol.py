"""Versioned evaluation intent; repository choice remains a human decision."""

from typing import Literal, Self

from pydantic import Field, model_validator

from testforge.core.base import Contract

Method = Literal["A", "B", "C", "TF", "TF-R"]


def default_methods() -> list[Method]:
    return ["A", "B", "C", "TF", "TF-R"]


class EvaluationProtocol(Contract):
    schema_v: Literal[1] = 1
    function_ids: list[str] = Field(min_length=1)
    methods: list[Method] = Field(default_factory=default_methods, min_length=1)
    repeats: int = Field(default=3, ge=1)
    provider: Literal["groq", "gemini"]
    model: str = Field(min_length=1)
    max_total_tokens: int = Field(gt=0)
    mode: Literal["replay", "live-record"] = "replay"
    constructed: bool = False

    @model_validator(mode="after")
    def unique_cohort(self) -> Self:
        if len(self.function_ids) != len(set(self.function_ids)):
            raise ValueError("Function cohort must be unique")
        if len(self.methods) != len(set(self.methods)):
            raise ValueError("Methods must be unique")
        if any(not identity.strip() for identity in self.function_ids):
            raise ValueError("Function IDs must be nonempty")
        return self
