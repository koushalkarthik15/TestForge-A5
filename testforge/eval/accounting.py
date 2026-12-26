"""Measured collection accounting, with explicit generation and measurement scopes."""

from typing import Any


def collection_counters(
    generations: list[dict[str, Any]], rows: list[dict[str, Any]], wall_seconds: float
) -> dict[str, Any]:
    unique = {generation["run_id"]: generation for generation in generations}.values()
    counters = {
        name: sum(g["counters"][name] for g in unique)
        for name in ("llm_calls", "input_tokens", "output_tokens")
    }
    counters["mutation_seconds"] = sum(
        g["counters"].get("mutation_seconds", 0) for g in unique
    ) + sum(row.get("mutation_seconds", 0) for row in rows)
    counters["wall_seconds"] = wall_seconds
    return counters


def case_provenance(generation: dict[str, Any] | None, observed: set[str]) -> list[str]:
    if not generation or not generation.get("counters", {}).get("llm_calls", 0):
        return ["no-model-calls"]
    return sorted(observed) or ["unknown"]
