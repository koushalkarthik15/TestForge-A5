"""Trusted child bootstrap for the explicitly limited dev subprocess backend."""

import ast
import functools
import importlib
import inspect
import json
import os
import sys
import textwrap
from pathlib import Path
from typing import Any

import coverage
import pytest


def main() -> None:
    """Collect test contexts and deny ordinary Python writes outside output temp space."""
    repo, output = Path(sys.argv[1]), Path(sys.argv[2])
    os.environ["TMPDIR"] = str(output)
    os.environ["HOME"] = str(output)
    paths: list[str] = json.loads(sys.argv[3])
    collect_only = sys.argv[4] == "1"
    sys.path[:0] = [str(repo / "src"), str(repo)]
    benchmark_disabled = (
        "pytest_benchmark.plugin" in os.environ.get("PYTEST_PLUGINS", "").split(",")
        and "--benchmark-disable" in os.environ.get("PYTEST_ADDOPTS", "").split()
    )
    if benchmark_disabled:
        # Compute only trusted plugin metadata before untrusted collection. Cache
        # the actual helper results; benchmark fixture/test behavior is unchanged.
        for module_name, attribute in (
            ("pytest_benchmark.session", "get_machine_id"),
            ("pytest_benchmark.utils", "get_project_name"),
        ):
            module = importlib.import_module(module_name)
            helper = functools.cache(getattr(module, attribute))
            setattr(module, attribute, helper)
            helper()
    blocked: list[str] = []
    tests: dict[str, str] = {}
    collection_errors: list[str] = []
    failures: list[dict[str, Any]] = []
    comparisons: list[tuple[str, str]] = []

    def allowed(path: object) -> bool:
        if isinstance(path, int):
            return True
        if not isinstance(path, str | bytes | os.PathLike):
            return False
        resolved = Path(os.fsdecode(path)).resolve()
        return resolved.is_relative_to(output)

    def audit(event: str, args: tuple[Any, ...]) -> None:
        targets: list[object] = []
        if event == "open":
            path, mode, flags = args
            if isinstance(path, str | bytes | os.PathLike) and (
                Path(os.fsdecode(path)).resolve() == Path(os.devnull).resolve()
            ):
                return
            if (isinstance(mode, str) and any(c in mode for c in "wax+")) or (
                isinstance(flags, int)
                and flags & (os.O_WRONLY | os.O_RDWR | os.O_CREAT | os.O_TRUNC | os.O_APPEND)
            ):
                targets = [args[0]]
        elif event in {"os.mkdir", "os.remove", "os.rmdir", "os.chmod", "os.truncate"}:
            targets = [args[0]]
        elif event in {"os.rename", "os.link", "os.symlink"}:
            targets = list(args[:2])
        for path in targets:
            if not allowed(path):
                blocked.append(str(path))
                raise PermissionError("Dev runner denied write outside temporary output")

    os.environ["COVERAGE_CORE"] = "ctrace"
    cov = coverage.Coverage(
        data_file=str(output / ".coverage"),
        branch=True,
        source=[str(repo)],
        config_file=False,
        omit=[
            str(repo / "tests" / "*"),
            str(repo / "test" / "*"),
            str(repo / "generated" / "*"),
            str(repo / "test_*.py"),
            str(repo / "*_test.py"),
            str(repo / "conftest.py"),
        ],
    )

    class Reports:
        """Attribute setup, test and teardown coverage to the same pytest node ID."""

        @pytest.hookimpl(hookwrapper=True)
        def pytest_runtest_protocol(self, item: Any) -> Any:
            cov.switch_context(item.nodeid)
            yield
            cov.switch_context("")

        def pytest_runtest_setup(self, item: Any) -> None:
            comparisons.clear()

        def pytest_assertrepr_compare(self, config: Any, op: str, left: Any, right: Any) -> None:
            if op == "==":
                try:
                    a, b = json.dumps(left, allow_nan=False), json.dumps(right, allow_nan=False)
                    if len(a) + len(b) <= 2048:
                        comparisons.append((a, b))
                except (TypeError, ValueError):
                    pass

        def pytest_runtest_logreport(self, report: Any) -> None:
            if report.failed:
                tests[report.nodeid] = "failed"
            elif report.when == "call" and tests.get(report.nodeid) != "failed":
                tests[report.nodeid] = report.outcome

        def pytest_exception_interact(self, node: Any, call: Any, report: Any) -> None:
            if call.excinfo is None:
                return
            frames = []
            for entry in call.excinfo.traceback:
                path = Path(str(entry.path)).resolve()
                local = path.is_relative_to(repo)
                frames.append(
                    {
                        "file": str(path.relative_to(repo)) if local else str(path),
                        "line": entry.lineno + 1,
                        "function": entry.name,
                        "in_repository": local,
                    }
                )
            value = call.excinfo.value
            # Pytest wraps collection ImportError in CollectError; use exception chaining,
            # never traceback-message substring matching, to retain the real import type.
            cursor = value
            visited = set()
            while cursor is not None and id(cursor) not in visited:
                visited.add(id(cursor))
                if isinstance(cursor, ImportError):
                    value = cursor
                    break
                cursor = cursor.__cause__ or cursor.__context__
            structured = {}
            if isinstance(value, AssertionError) and len(comparisons) == 1 and hasattr(node, "obj"):
                try:
                    tree = ast.parse(textwrap.dedent(inspect.getsource(node.obj)))
                    assertions = [n for n in ast.walk(tree) if isinstance(n, ast.Assert)]
                    expression = assertions[0].test if len(assertions) == 1 else None
                    if (
                        isinstance(expression, ast.Compare)
                        and len(expression.ops) == 1
                        and isinstance(expression.ops[0], ast.Eq)
                        and isinstance(expression.left, ast.Call)
                    ):
                        expected = json.dumps(
                            ast.literal_eval(expression.comparators[0]), allow_nan=False
                        )
                        inputs = json.dumps(
                            {
                                "args": [ast.literal_eval(n) for n in expression.left.args],
                                "kwargs": {
                                    n.arg: ast.literal_eval(n.value)
                                    for n in expression.left.keywords
                                },
                            },
                            allow_nan=False,
                        )
                        actual, measured_expected = comparisons[0]
                        if expected == measured_expected:
                            structured = {"expected": expected, "actual": actual, "inputs": inputs}
                except (ValueError, TypeError, OSError, SyntaxError):
                    pass
            failures.append(
                {
                    **structured,
                    "nodeid": report.nodeid,
                    "phase": getattr(report, "when", "collect"),
                    "exception_type": type(value).__name__,
                    "message": str(value),
                    "missing_module": getattr(value, "name", None),
                    "frames": frames,
                    "traceback": "\n".join(str(report.longrepr).splitlines()[-40:]),
                }
            )

        def pytest_collectreport(self, report: Any) -> None:
            if report.failed:
                collection_errors.append(str(report.longrepr))

    sys.addaudithook(audit)
    cov.start()
    arguments = [
        "-q",
        "-p",
        "no:cacheprovider",
        "--basetemp",
        str(output / "pytest-tmp"),
        "--log-file",
        str(output / "pytest.log"),
    ]
    if benchmark_disabled:
        arguments.extend(["--benchmark-storage", str(output / "benchmarks")])
    if collect_only:
        arguments.append("--collect-only")
    arguments.extend(paths)
    status = int(pytest.main(arguments, plugins=[Reports()]))
    cov.stop()
    cov.save()
    report_path = output / "coverage.json"
    coverage_error = None
    try:
        cov.json_report(outfile=str(report_path), show_contexts=True)
        # coverage.py repeats file-level evidence in per-function/class summaries.
        # Keep the complete file-level lines, arcs and per-test contexts used by
        # TestForge, without those duplicate trees or test-code coverage.
        coverage_report = json.loads(report_path.read_text())
        for file_report in coverage_report.get("files", {}).values():
            file_report.pop("functions", None)
            file_report.pop("classes", None)
        coverage_report["testforge_coverage_format"] = "source-file-contexts-v1"
        report_path.write_text(json.dumps(coverage_report, separators=(",", ":")))
    except coverage.exceptions.NoDataError:
        coverage_error = "No coverage data collected"
    (output / "report.json").write_text(
        json.dumps(
            {
                "returncode": status,
                "tests": tests,
                "failures": failures,
                "collection_errors": collection_errors,
                "writes_blocked": blocked,
                "coverage_error": coverage_error,
            }
        )
    )

    raise SystemExit(status)


if __name__ == "__main__":
    main()
