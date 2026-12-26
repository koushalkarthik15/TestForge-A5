"""Attribute baseline line/branch evidence and failures without stopping on assertion failures."""

import ast
import os
from pathlib import Path

from pydantic import Field

from testforge.analysis.scanner import FunctionRef, call_name, permitted_path
from testforge.core.base import Contract
from testforge.core.config import Settings
from testforge.exec.project import inspect_project
from testforge.exec.sandbox import ExecutionResult, TestExecutor, run_tests


class FunctionCoverage(Contract):
    """Coverage evidence, not a claim of correctness; missing measurements stay explicit."""

    covered_lines: list[int] = Field(default_factory=list)
    missing_lines: list[int] = Field(default_factory=list)
    covered_branches: list[tuple[int, int]] = Field(default_factory=list)
    missing_branches: list[tuple[int, int]] = Field(default_factory=list)
    tests: list[str] = Field(default_factory=list)
    only_failing_tests: bool = False
    available: bool = True
    mapping_scope: str = "coverage"
    coverage_gap: float = 1


class BaselineReport(Contract):
    """Raw execution and per-function results, retaining failed baseline tests."""

    execution: ExecutionResult
    functions: dict[str, FunctionCoverage]
    failing_tests: list[str]
    environment_failed: bool
    mutation_status: str = "unavailable: baseline analysis does not measure mutation"


def collect_baseline(
    root: Path,
    functions: list[FunctionRef],
    settings: Settings,
    *,
    executor: TestExecutor | None = None,
) -> BaselineReport:
    """Run existing tests in a disposable copy and identify coverage from only failing tests."""
    paths = inspect_project(root)["pytest_testpaths"]
    if not paths:
        paths = [name for name in ("tests", "test") if (root / name).is_dir()]
    if not paths:
        paths = [p.name for p in root.glob("test_*.py") if not p.is_symlink()]
    if not paths:
        raise ValueError("No existing pytest test directory or root test_*.py files found")
    execution = (executor or run_tests)(root, paths, settings.test_timeout_s, settings=settings)
    failing = sorted(name for name, status in execution.tests.items() if status == "failed")
    files = execution.coverage.get("files", {})
    measurements = {}
    fallback = infer_test_map(root, functions)
    for function in functions:
        data = files.get(function.file_path)
        if data is None:
            measurements[function.function_id] = FunctionCoverage(
                available=False,
                tests=fallback.get(function.function_id, []),
                mapping_scope="import_name"
                if fallback.get(function.function_id)
                else "unavailable",
            )
            continue
        owned = set(function.owned_lines)
        covered = sorted(owned.intersection(data.get("executed_lines", [])))
        missing = sorted(owned.intersection(data.get("missing_lines", [])))
        covered_branches = [tuple(b) for b in data.get("executed_branches", []) if b[0] in owned]
        missing_branches = [tuple(b) for b in data.get("missing_branches", []) if b[0] in owned]
        contexts = {
            context
            for line, values in data.get("contexts", {}).items()
            if int(line) in owned
            for context in values
            if context
        }
        denominator = len(covered) + len(missing) + len(covered_branches) + len(missing_branches)
        measurements[function.function_id] = FunctionCoverage(
            covered_lines=covered,
            missing_lines=missing,
            covered_branches=covered_branches,
            missing_branches=missing_branches,
            tests=sorted(contexts) or fallback.get(function.function_id, []),
            mapping_scope="coverage"
            if contexts
            else "import_name"
            if fallback.get(function.function_id)
            else "unavailable",
            only_failing_tests=bool(contexts) and contexts.issubset(failing),
            coverage_gap=1 - (len(covered) + len(covered_branches)) / denominator
            if denominator
            else 1,
        )
    environment_failed = (
        execution.returncode not in (0, 1)
        or execution.timed_out
        or bool(execution.collection_errors)
        or not execution.protected_unchanged
        or bool(execution.writes_blocked)
        or not execution.tests
        or not execution.coverage
    )
    return BaselineReport(
        execution=execution,
        functions=measurements,
        failing_tests=failing,
        environment_failed=environment_failed,
    )


def infer_test_map(root: Path, functions: list[FunctionRef]) -> dict[str, list[str]]:
    """Infer direct imported calls when contexts are absent; never infer actual coverage."""
    targets = {}
    for function in functions:
        parts = Path(function.file_path).with_suffix("").parts
        if parts[0] == "src":
            parts = parts[1:]
        if parts[-1] == "__init__":
            parts = parts[:-1]
        targets[".".join(parts) + "." + function.qualified_name] = function.function_id
    mapped: dict[str, set[str]] = {f.function_id: set() for f in functions}
    for directory, dirs, files in os.walk(root, followlinks=False):
        folder = Path(directory)
        dirs[:] = [
            d
            for d in dirs
            if not (folder / d).is_symlink() and permitted_path((folder / d).relative_to(root))
        ]
        for name in files:
            path = folder / name
            if (
                not name.startswith("test_")
                or path.suffix != ".py"
                or path.is_symlink()
                or not permitted_path(path.relative_to(root))
            ):
                continue
            try:
                tree = ast.parse(path.read_text())
            except SyntaxError:
                continue
            aliases = {}
            for node in ast.walk(tree):
                if isinstance(node, ast.Import):
                    aliases.update(
                        {
                            a.asname or a.name.split(".")[0]: a.name
                            if a.asname
                            else a.name.split(".")[0]
                            for a in node.names
                        }
                    )
                elif isinstance(node, ast.ImportFrom):
                    aliases.update(
                        {a.asname or a.name: f"{node.module}.{a.name}" for a in node.names}
                    )
            for node in ast.walk(tree):
                if not isinstance(node, ast.FunctionDef) or not node.name.startswith("test_"):
                    continue
                test_id = f"{path.relative_to(root).as_posix()}::{node.name}"
                for call in ast.walk(node):
                    if not isinstance(call, ast.Call):
                        continue
                    head, _, tail = call_name(call.func).partition(".")
                    resolved = aliases.get(head, head) + ("." + tail if tail else "")
                    if resolved in targets:
                        mapped[targets[resolved]].add(test_id)
    return {identity: sorted(tests) for identity, tests in mapped.items()}
