"""Canonical original baseline plus observed coverage from accepted candidate tests."""

from typing import Any


def cumulative_coverage(
    baseline: dict[str, Any], functions: list[dict[str, Any]], executions: list[dict[str, Any]]
) -> dict[str, Any]:
    result = {}
    for function in functions:
        identity = function["function_id"]
        before = baseline.get(identity)
        if not before or not before.get("available", False):
            continue
        lines = set(before["covered_lines"])
        branches = {tuple(b) for b in before["covered_branches"]}
        all_lines = lines | set(before["missing_lines"])
        all_branches = branches | {tuple(b) for b in before["missing_branches"]}

        original = coverage_values(lines, branches, all_lines, all_branches)
        for execution in executions:
            data = execution.get("coverage", {}).get("files", {}).get(function["file_path"], {})
            lines.update(all_lines.intersection(data.get("executed_lines", [])))
            branches.update(
                all_branches.intersection(tuple(b) for b in data.get("executed_branches", []))
            )
        result[identity] = dict(
            before=original,
            after=coverage_values(lines, branches, all_lines, all_branches),
            scope="observed union of baseline and accepted test executions",
        )
    return result


def coverage_values(
    lines: set[int],
    branches: set[tuple[int, int]],
    all_lines: set[int],
    all_branches: set[tuple[int, int]],
) -> dict[str, Any]:
    return dict(
        covered_lines=sorted(lines),
        covered_branches=sorted(branches),
        line_fraction=len(lines) / len(all_lines) if all_lines else None,
        branch_fraction=len(branches) / len(all_branches) if all_branches else None,
    )
