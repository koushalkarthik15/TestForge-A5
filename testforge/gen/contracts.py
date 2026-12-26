"""Strict Writer/Critic outputs; provenance labels are not correctness claims."""

import ast
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field


class AssertionBasis(BaseModel):
    """One assertion's declared source basis."""

    model_config = ConfigDict(extra="forbid", strict=True)
    line: int = Field(ge=1)
    basis: Literal["docstring", "type_hint", "call_site", "none"]
    note: str


class WriterResponse(BaseModel):
    """Untrusted candidate source and assertion metadata, never executable on parsing."""

    model_config = ConfigDict(extra="forbid", strict=True)
    test_code: str = Field(min_length=1)
    assertions: list[AssertionBasis]


class CriticResponse(BaseModel):
    """A diagnosis only; the Writer remains responsible for code."""

    model_config = ConfigDict(extra="forbid", strict=True)
    diagnosis: Literal[
        "wrong_expected_value", "missing_setup", "wrong_call", "weak_assertion", "other"
    ]
    evidence: list[str]
    fix_instruction: str
    suspects_source_bug: bool


def test_label(
    output: WriterResponse, available_bases: set[str] | None = None
) -> Literal["SPEC_GROUNDED", "CHARACTERISATION"]:
    """Require exact nonempty assertion-line coverage before trusting declared bases."""
    try:
        lines = {
            n.lineno for n in ast.walk(ast.parse(output.test_code)) if isinstance(n, ast.Assert)
        }
    except SyntaxError:
        return "CHARACTERISATION"
    metadata = [a.line for a in output.assertions]
    if (
        lines
        and set(metadata) == lines
        and len(metadata) == len(lines)
        and all(
            a.basis != "none" and (available_bases is None or a.basis in available_bases)
            for a in output.assertions
        )
    ):
        return "SPEC_GROUNDED"
    return "CHARACTERISATION"


test_label.__test__ = False  # type: ignore[attr-defined]
