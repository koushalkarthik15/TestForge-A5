"""TestForge owns mutation selection, sanity checks and normalized final records."""

import difflib
import hashlib
import json
import statistics
import time
from dataclasses import asdict
from pathlib import Path, PurePosixPath
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from testforge.analysis.scanner import FunctionRef
    from testforge.exec.isolated import IsolatedSession
    from testforge.mutation.session import MutationSession

from testforge.core.config import Settings
from testforge.core.events import EventType
from testforge.core.reasons import ReasonCode
from testforge.core.resources import resource_path
from testforge.mutation.backends import backend_version, create_backend
from testforge.mutation.container import WarmContainer
from testforge.mutation.evidence import emit
from testforge.mutation.operators import classify, sample
from testforge.mutation.registry import BackendRegistry
from testforge.mutation.runner import (
    Execution,
    Mutant,
    MutantResult,
    canary_normalize,
    execution_reason,
    normalize,
)
from testforge.mutation.scoring import score
from testforge.mutation.selection import select_tests


def test_metadata(output: str) -> dict[str, object]:
    """Read wrapper metadata, never infer test IDs from human pytest formatting."""
    rows = [line for line in output.splitlines() if line.startswith("TESTFORGE_REPORT=")]
    if not rows:
        return {}
    value: dict[str, object] = json.loads(rows[-1].split("=", 1)[1])
    return value


class MutationOrchestrator:
    """One isolated function checkpoint; pipeline iteration belongs to Day 3."""

    def __init__(self, settings: Settings, *, image: str | None = None) -> None:
        self.settings = settings
        self.image = image

    def start_session(
        self, execution: "IsolatedSession", function: "FunctionRef", cache: Path
    ) -> "MutationSession":
        """Pipeline entry point for persistent isolated per-function orchestration."""
        from testforge.mutation.session import MutationSession

        return MutationSession(
            execution,
            function.file_path,
            function.start_line,
            function.end_line,
            function.function_id,
            self.settings,
            cache,
        )

    def run(
        self,
        target: Path,
        file: str,
        start: int,
        end: int,
        output: Path,
        *,
        covering: list[str] | None = None,
        generated: list[str] | None = None,
        module_files: list[str] | None = None,
        function_id: str | None = None,
        selected_keys: set[str] | None = None,
    ) -> dict[str, object]:
        """Run baseline/canaries then a full capped set, saving honest evidence."""
        backend_name = self.settings.mutation_backend
        version = backend_version(backend_name)
        relative = PurePosixPath(file)
        if relative.is_absolute() or ".." in relative.parts or relative.suffix != ".py":
            raise ValueError("Expected a relative Python source file")
        if start < 1 or end < start:
            raise ValueError("Invalid target function line range")
        function_id = function_id or f"{file}:{start}-{end}"
        report: dict[str, object] = {
            "schema_version": 1,
            "backend": backend_name,
            "backend_version": version,
            "operator_policy_hash": hashlib.sha256(
                Path(__file__).with_name("operators.py").read_bytes()
            ).hexdigest(),
            "function_id": function_id,
            "scope": "selected-tests-only",
            "mode": "isolated-contract-checkpoint",
            "effective_settings": self.settings.model_dump(),
            "canaries": [],
            "results": [],
        }
        started = time.monotonic()
        try:
            with WarmContainer(target, self.settings, output, image=self.image) as sandbox:
                receipt = resource_path(f"docs/verification/{backend_name}-enablement.json")
                report["backend_enabled"] = BackendRegistry(receipt).enabled(
                    backend_name, version, sandbox.image_id
                )
                source = sandbox.read("/work/repo/" + file)
                if end > len(source.splitlines()):
                    raise ValueError("Target range exceeds source")
                # Reject partial functions and nested scopes instead of trusting CLI ranges.
                import ast

                tree = ast.parse(source)
                nodes = [
                    n
                    for n in ast.walk(tree)
                    if isinstance(n, ast.FunctionDef) and n.lineno == start and n.end_lineno == end
                ]
                if len(nodes) != 1:
                    raise ValueError("Range must identify exactly one whole function")
                function = nodes[0]
                nested = {
                    line
                    for child in ast.walk(function)
                    if isinstance(child, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef))
                    and child is not function
                    for line in range(child.lineno, (child.end_lineno or child.lineno) + 1)
                }
                collection = sandbox.execute(
                    ["python", "/opt/testforge/wrapper.py", "--collect-only"],
                    self.settings.test_timeout_s,
                )
                status, _ = normalize(collection.output, collection.timed_out, "")
                if status != "SURVIVED":
                    raise RuntimeError("ESCALATE_ENVIRONMENT: test collection failed")
                metadata = test_metadata(collection.output)
                test_ids = metadata.get("tests", [])
                if not isinstance(test_ids, list):
                    raise ValueError("Invalid collection metadata")
                all_tests = list(map(str, test_ids))
                if not all_tests:
                    raise RuntimeError("ESCALATE_ENVIRONMENT: no collected tests")
                tests = select_tests(all_tests, covering or [], generated or [], module_files or [])
                report.update(
                    selected_tests=list(tests),
                    selected_test_count=len(tests),
                    full_test_count=len(all_tests),
                    image_id=sandbox.image_id,
                )
                baseline: list[Execution] = []
                for _ in range(self.settings.validity_reruns):
                    baseline.append(
                        sandbox.execute(
                            ["python", "/opt/testforge/wrapper.py", *tests],
                            self.settings.test_timeout_s,
                        )
                    )
                report["baseline"] = [row.model_dump() for row in baseline]
                if any(
                    normalize(row.output, row.timed_out, "")[0] != "SURVIVED" for row in baseline
                ):
                    raise RuntimeError("ERROR_FLAKY_BASELINE: selected baseline did not pass 3/3")
                timeout = max(
                    self.settings.mutant_timeout_floor_s,
                    self.settings.mutant_timeout_multiplier
                    * statistics.median(row.duration_s for row in baseline),
                )
                report["mutant_timeout_s"] = timeout
                lines: set[int] = set()
                for row in baseline:
                    data = test_metadata(row.output).get("covered", {})
                    if isinstance(data, dict):
                        lines.update(int(n) for n in data.get(file, []))
                canaries = []
                body_line = function.body[0].lineno
                original_lines = source.splitlines(keepends=True)
                indent = original_lines[body_line - 1][
                    : len(original_lines[body_line - 1])
                    - len(original_lines[body_line - 1].lstrip())
                ]
                error_source = "".join(
                    original_lines[: body_line - 1]
                    + [indent + "raise RuntimeError('TESTFORGE_CANARY')\n"]
                    + original_lines[body_line - 1 :]
                )
                for name, code, expected in [
                    ("identical", source, "SURVIVED"),
                    ("first-line-error", error_source, "KILLED"),
                ]:
                    sandbox.write("/work/repo/" + file, code)
                    result = sandbox.execute(
                        ["python", "/opt/testforge/wrapper.py", *tests], timeout
                    )
                    actual, _ = canary_normalize(result.output, result.timed_out, "", file)
                    canaries.append(
                        {
                            "name": name,
                            "expected": expected,
                            "actual": actual,
                            "execution": result.model_dump(),
                        }
                    )
                    sandbox.write("/work/repo/" + file, source)
                    report["canaries"] = canaries
                    emit(
                        output,
                        self.settings,
                        function_id,
                        EventType.MUTATION_CANARY_CHECKED,
                        {"backend": backend_name, "backend_version": version, **canaries[-1]},
                    )
                    if actual != expected:
                        raise RuntimeError("ERROR_CANARY_FAILED: " + name)
                backend = create_backend(backend_name, sandbox)
                candidates = []
                discovery_start = time.monotonic()
                for native_row in backend.discover(file, line_range=(start, end)):
                    mutated = str(native_row["mutated"])
                    group = classify(source, mutated, start, end)
                    first, last = int(str(native_row["start"])), int(str(native_row["end"]))
                    if group and not set(range(first, last + 1)) & nested:
                        candidates.append(
                            Mutant.create(
                                file,
                                str(native_row["operator"]),
                                int(str(native_row["occurrence"])),
                                first,
                                last,
                                group,
                                source,
                                mutated,
                            )
                        )
                chosen = sample(
                    candidates, self.settings.mutant_cap, self.settings.llm_seed, function_id
                )
                report["available_groups"] = sorted({m.group for m in candidates})
                if selected_keys is not None:
                    chosen = [m for m in chosen if m.mutant_key in selected_keys]
                backend.prepare(chosen, tests, timeout)
                report["selected_mutants"] = [m.model_dump() for m in chosen]
                report["setup_seconds"] = time.monotonic() - started
                report["discovery_seconds"] = time.monotonic() - discovery_start
                records = []
                execute_start = time.monotonic()
                for mutant in chosen:
                    retries = 0
                    executions: list[Execution] = []
                    raw = Execution(output="", timed_out=False, duration_s=0)
                    wrapper_exit = None
                    status = "UNRUN"
                    if not set(range(mutant.start_line, mutant.end_line + 1)) & lines:
                        status = "NOT_COVERED"
                    elif (
                        self.settings.max_mutation_seconds is None
                        or time.monotonic() - execute_start < self.settings.max_mutation_seconds
                    ):
                        for attempt in range(2):
                            raw = backend.run(mutant, tests, timeout)
                            executions.append(raw)
                            status, wrapper_exit = normalize(
                                raw.output, raw.timed_out, raw.native_status
                            )
                            if status not in {"ERROR", "TIMEOUT"} or attempt == 1:
                                break
                            retries += 1
                    failed = test_metadata(raw.output).get("failed")
                    record = MutantResult(
                        mutant=mutant,
                        status=status,
                        status_reason=execution_reason(raw, status, wrapper_exit),
                        wrapper_exit=wrapper_exit,
                        killed_by=str(failed) if failed else None,
                        duration_s=sum(e.duration_s for e in executions),
                        backend=backend.name,
                        backend_version=backend.version,
                        diff="\n".join(
                            difflib.unified_diff(
                                source.splitlines(),
                                mutant.mutated.splitlines(),
                                fromfile="a/" + file,
                                tofile="b/" + file,
                                lineterm="",
                            )
                        ),
                        native_status=raw.native_status,
                        retries=retries,
                    )
                    records.append(record)
                    (output / f"mutant-{mutant.mutant_key}.json").write_text(
                        json.dumps(
                            {
                                "record": record.model_dump(),
                                "execution": raw.model_dump(),
                                "attempts": [e.model_dump() for e in executions],
                            },
                            indent=2,
                        )
                    )
                report["results"] = [r.model_dump() for r in records]
                scores = score([r.status for r in records])
                report["score"] = asdict(scores)
                report["execution_seconds"] = time.monotonic() - execute_start
                executed = sum(r.status not in {"NOT_COVERED", "UNRUN"} for r in records)
                report["seconds_per_mutant"] = (
                    (time.monotonic() - execute_start) / executed if executed else None
                )
                report["status"] = (
                    "ESCALATE_ENVIRONMENT"
                    if executed and scores.errors / executed > self.settings.mutation_error_fraction
                    else "complete"
                )
                emit(output, self.settings, function_id, EventType.MUTATION_COMPLETED, report)
        except Exception as error:
            report["status"] = "INVALID" if str(error).startswith("INVALID:") else "failed"
            report["error"] = str(error)
            if output.exists():
                reason = (
                    ReasonCode.ERROR_CANARY_FAILED
                    if "ERROR_CANARY_FAILED" in str(error)
                    else ReasonCode.ERROR_FLAKY_BASELINE
                    if "ERROR_FLAKY_BASELINE" in str(error)
                    else ReasonCode.ESCALATE_ENVIRONMENT
                )
                emit(output, self.settings, function_id, EventType.ESCALATED, report, reason)
            raise
        finally:
            if output.exists():
                report["wall_seconds"] = time.monotonic() - started
                (output / "report.json").write_text(json.dumps(report, indent=2))
        return report
