"""Day 1 analysis workflow; no providers, mutation adapters or test acceptance."""

import json
import platform
import subprocess
import time
from datetime import UTC, datetime
from importlib.resources import files
from pathlib import Path
from typing import Any
from uuid import uuid4

import yaml

from testforge.analysis.baseline import collect_baseline
from testforge.analysis.churn import measure_churn
from testforge.analysis.risk import RawRisk, rank_functions
from testforge.analysis.scanner import scan_repository
from testforge.core.config import Settings
from testforge.core.events import Event, EventType
from testforge.core.models import Counters
from testforge.core.reasons import ReasonCode
from testforge.exec.sandbox import TestExecutor, snapshot
from testforge.exec.validity import ValidityResult, validate_candidate
from testforge.store.artifacts import put_json


def analyze(
    target: Path,
    output: Path,
    settings: Settings,
    *,
    trusted_dev: bool,
    as_of: str | None = None,
    top_n: int | None = None,
    candidate: Path | None = None,
    executor: TestExecutor | None = None,
) -> dict[str, Any]:
    """Inspect and execute an explicitly trusted target in disposable dev copies only."""
    if not trusted_dev:
        raise ValueError("Explicit --trusted-dev acknowledgement is required")
    target, output = target.resolve(), output.resolve()
    if not target.is_dir() or output.is_relative_to(target):
        raise ValueError("Output must be outside the target repository")
    if top_n is not None and top_n <= 0:
        raise ValueError("top_n must be positive")
    when = datetime.fromisoformat(as_of) if as_of else datetime.now(UTC)
    if when.tzinfo is None:
        raise ValueError("as_of must include a timezone")
    candidate_source = None
    if candidate is not None:
        if (
            candidate.suffix != ".py"
            or not candidate.name.startswith("test_")
            or "secret" in candidate.name.lower()
            or candidate.is_symlink()
        ):
            raise ValueError("Candidate must be a regular test_*.py source file")
        candidate_source = candidate.read_text()
    target_hashes = snapshot(target)
    output.mkdir(parents=True, exist_ok=False)
    started = time.perf_counter()
    run_id = str(uuid4())
    tool = subprocess.run(
        ["git", "rev-parse", "HEAD"],
        cwd=Path(__file__).resolve().parents[2],
        capture_output=True,
        text=True,
        timeout=10,
    )
    tool_sha = tool.stdout.strip() if tool.returncode == 0 else "uncommitted"
    report: dict[str, Any] = {
        "run_id": run_id,
        "status": "analyzing",
        "target": str(target),
        "mode": "docker isolated" if executor else "dev mode, not safe for untrusted code",
        "replay": False,
        "scope": "Day 1 analysis only; no LLM generation, mutation or acceptance",
        "privacy": (
            "Tests run locally. In future live generation, snippets go to the configured provider."
        ),
        "mutation_status": "unavailable: baseline analysis does not measure mutation",
        "effective_config": settings.model_dump(),
        "config_hash": settings.config_hash,
        "as_of": when.isoformat(),
        "tool_sha": tool_sha,
        "python_version": platform.python_version(),
        "layout": "src" if (target / "src").is_dir() else "flat",
        "test_framework": "pytest",
        "dependency_files": [
            p
            for p in (
                "pyproject.toml",
                "setup.py",
                "requirements.txt",
                "requirements-dev.txt",
                "setup.cfg",
            )
            if (target / p).is_file()
        ],
        "selected_function_ids": [],
        "target_file_hashes": target_hashes,
    }

    def emit(
        kind: EventType,
        node: str,
        value: Any,
        *,
        reason: ReasonCode | None = None,
        decision: str = "",
        function_id: str | None = None,
    ) -> None:
        artifact = put_json(output / "artifacts", value)
        event = Event(
            run_id=run_id,
            function_id=function_id,
            node=node,
            event=kind,
            ts=datetime.now(UTC),
            config_hash=settings.config_hash,
            tool_sha=tool_sha,
            reason_code=reason,
            decision=decision,
            evidence=[artifact],
            counters=Counters(wall_seconds=time.perf_counter() - started),
        )
        with (output / "events.jsonl").open("a") as stream:
            stream.write(event.model_dump_json() + "\n")

    def record_validity(result: ValidityResult, node: str) -> None:
        safety = result.safety
        emit(
            EventType.SAFETY_CHECKED,
            node,
            safety.model_dump(),
            reason=safety.reason,
            decision="block" if safety.blocked else "warn" if safety.warnings else "",
        )
        measured = (
            [result.collection] if result.collection is not None else []
        ) + result.executions
        for execution in measured:
            emit(EventType.TEST_EXECUTED, node, execution.model_dump())
        emit(
            EventType.VALIDITY_CHECKED,
            node,
            result.model_dump(),
            reason=result.reason if not result.valid else None,
            decision="reject" if not result.valid else "",
        )

    def finish(status: str) -> dict[str, Any]:
        if snapshot(target) != target_hashes:
            status = "environment_failed"
            report["environment_error"] = "Target files changed during analysis"
            emit(
                EventType.ESCALATED,
                "report",
                {"error": report["environment_error"]},
                reason=ReasonCode.ESCALATE_ENVIRONMENT,
                decision="stop",
            )
        report["status"] = status
        report["wall_seconds"] = time.perf_counter() - started
        emit(EventType.RUN_FINISHED, "report", report)
        (output / "report.json").write_text(json.dumps(report, indent=2, sort_keys=True) + "\n")
        return report

    emit(EventType.RUN_STARTED, "ingest", report)
    patterns = yaml.safe_load(
        files("testforge.analysis").joinpath("testability_patterns.yaml").read_text()
    )
    report["testability_patterns"] = patterns
    try:
        functions = scan_repository(target, settings, patterns)
        baseline = collect_baseline(target, functions, settings, executor=executor)
    except (ValueError, SyntaxError, OSError, subprocess.TimeoutExpired) as error:
        report["environment_error"] = str(error)
        emit(
            EventType.ESCALATED,
            "baseline",
            {"error": str(error)},
            reason=ReasonCode.ESCALATE_ENVIRONMENT,
            decision="stop",
        )
        return finish("environment_failed")
    report["baseline"] = baseline.model_dump()
    emit(EventType.BASELINE_COMPLETED, "baseline", report["baseline"])
    if baseline.environment_failed:
        emit(
            EventType.ESCALATED,
            "baseline",
            report["baseline"],
            reason=ReasonCode.ESCALATE_ENVIRONMENT,
            decision="stop",
        )
        return finish("environment_failed")
    for function in functions:
        if (
            baseline.functions[function.function_id].only_failing_tests
            and function.exclusion is None
        ):
            function.exclusion = ReasonCode.SKIP_BASELINE_FAILING
    report["functions"] = [f.model_dump(exclude={"source"}) for f in functions]
    for function in report["functions"]:
        reason = ReasonCode(function["exclusion"]) if function["exclusion"] else None
        emit(
            EventType.FUNCTION_INDEXED,
            "index",
            function,
            reason=reason,
            decision="exclude" if reason else "",
            function_id=function["function_id"],
        )
    churn = measure_churn(target, functions, settings, when)
    report["churn"] = churn.model_dump()
    if not churn.available:
        emit(
            EventType.ASSUMPTION_VIOLATED,
            "churn",
            {"assumption_id": "A1", "warning": "No target Git history; churn unavailable"},
        )
    raw = []
    for function in functions:
        if function.exclusion is not None:
            continue
        history = churn.functions[function.function_id]
        raw.append(
            RawRisk(
                function_id=function.function_id,
                churn_count=history.count,
                relative_churn=history.relative,
                complexity=function.complexity,
                coverage_gap=baseline.functions[function.function_id].coverage_gap,
                churn_scope=history.scope,
                churn_available=churn.available,
            )
        )
    ranked = rank_functions(raw, churn.commits_in_window, settings)
    report["ranked"] = [r.model_dump() for r in ranked]
    for row in report["ranked"]:
        emit(EventType.RISK_COMPUTED, "risk", row, function_id=row["function_id"])
    report["selected_function_ids"] = [r.function_id for r in ranked[: top_n or settings.top_n]]
    report["selection_status"] = "selected for inspection; generation has not started"
    emit(EventType.TARGETS_SELECTED, "select", report["selected_function_ids"])
    # Import smoke test: never guess function arguments or execute unknown constructors.
    indexed_functions = {function.function_id: function for function in functions}
    preflight_candidates = [
        indexed_functions[identity] for identity in report["selected_function_ids"]
    ] + functions
    preflight_function = next(
        (
            f
            for f in preflight_candidates
            if f.exclusion in (None, ReasonCode.SKIP_TRIVIAL)
            and ("." not in f.qualified_name or f.is_method)
        ),
        None,
    )
    if preflight_function is None:
        report["environment_error"] = "No importable function for preflight"
        emit(
            EventType.ESCALATED,
            "preflight",
            report,
            decision="stop",
            reason=ReasonCode.ESCALATE_ENVIRONMENT,
        )
        return finish("environment_failed")
    module = Path(preflight_function.file_path).with_suffix("").parts
    if module[0] == "src":
        module = module[1:]
    if module[-1] == "__init__":
        module = module[:-1]
    name = preflight_function.qualified_name
    expression = f"import_module({'.'.join(module)!r})"
    for attribute in name.split("."):
        expression = f"getattr({expression}, {attribute!r})"
    code = (
        "from importlib import import_module\n\n"
        f"def test_preflight_import():\n    assert callable({expression})\n"
    )
    report["preflight_test_artifact"] = put_json(
        output / "artifacts",
        {
            "filename": "test_testforge_preflight.py",
            "test_code": code,
            "scope": "Import smoke test only; no function behaviour asserted",
        },
    )
    preflight = validate_candidate(
        target, code, "test_testforge_preflight.py", settings, executor=executor
    )
    report["preflight"] = preflight.model_dump()
    record_validity(preflight, "preflight")
    if not preflight.valid:
        emit(
            EventType.ESCALATED,
            "preflight",
            report["preflight"],
            decision="stop",
            reason=ReasonCode.ESCALATE_ENVIRONMENT,
        )
        return finish("environment_failed")
    emit(
        EventType.PREFLIGHT_OK,
        "preflight",
        report["preflight"],
        function_id=preflight_function.function_id,
    )
    if candidate is not None and candidate_source is not None:
        report["candidate_test_artifact"] = put_json(
            output / "artifacts",
            {
                "filename": candidate.name,
                "test_code": candidate_source,
            },
        )
        validity = validate_candidate(
            target, candidate_source, candidate.name, settings, executor=executor
        )
        report["candidate_validity"] = validity.model_dump()
        record_validity(validity, "candidate_validity")
        if not validity.valid:
            return finish("candidate_invalid")
    return finish("analysis_complete")
