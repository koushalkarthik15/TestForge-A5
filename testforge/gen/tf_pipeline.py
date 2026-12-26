"""Full TF pipeline: real isolated execution and mutation-based acceptance."""

import hashlib
import json
import time
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Literal
from uuid import uuid4

from langgraph.checkpoint.sqlite import SqliteSaver
from langsmith import tracing_context

from testforge.analysis.baseline import FunctionCoverage
from testforge.analysis.pipeline import analyze
from testforge.analysis.risk import RankedRisk
from testforge.analysis.scanner import scan_repository
from testforge.core.config import Settings
from testforge.core.events import Event, EventType
from testforge.core.models import Counters, FunctionState, FunctionStatus
from testforge.core.reasons import ReasonCode
from testforge.core.resources import resource_path
from testforge.exec.environment import inspect_runtime
from testforge.exec.guard import single_execution
from testforge.exec.isolated import IsolatedExecutor
from testforge.exec.metadata_preparation import prepare_metadata
from testforge.exec.preparation import preparation_plan
from testforge.exec.prepared import prepare_environment
from testforge.exec.project import assess_environment
from testforge.exec.readiness import Readiness
from testforge.exec.sandbox import snapshot
from testforge.gen.llm.provider import LLMProvider
from testforge.gen.pipeline import clean
from testforge.gen.policy import order_selection
from testforge.gen.policy_identity import generation_policy_hash
from testforge.gen.telemetry import ObservedIsolatedSession, ObservedKillMatrix
from testforge.gen.tf_runtime import TFRuntime
from testforge.graph.build import build_graph
from testforge.graph.invariants import check_invariants
from testforge.mutation.backends import backend_version
from testforge.mutation.container import WarmContainer, image_for_backend
from testforge.mutation.orchestrator import MutationOrchestrator
from testforge.mutation.registry import BackendRegistry
from testforge.mutation.selection import select_tests
from testforge.store.artifacts import put_json
from testforge.store.db import RunStore
from testforge.store.patches import new_file_patch


@single_execution
def generate_tf(
    target: Path,
    output: Path,
    settings: Settings,
    *,
    provider: LLMProvider,
    model: str,
    method: Literal["TF", "TF-R"] = "TF",
    provider_name: Literal["groq", "gemini"] = "groq",
    function_ids: list[str] | None = None,
    top_n: int | None = None,
    mode: str = "replay",
    sample_index: int = 0,
    credentials: tuple[str, ...] = (),
    as_of: str | None = None,
    cache_directory: Path | None = None,
) -> dict[str, Any]:
    """Only a certified backend may enter full TF; no dev execution fallback."""
    target, output = target.resolve(), output.resolve()
    if output.is_relative_to(target):
        raise ValueError("Output must be outside target")
    if cache_directory is not None and cache_directory.resolve().is_relative_to(target):
        raise ValueError("Mutation cache must be outside the target")
    provider_directory = getattr(provider, "directory", None)
    if isinstance(provider_directory, Path) and provider_directory.resolve().is_relative_to(target):
        raise ValueError("Provider recordings/cache must be outside the target")
    from testforge.gen.llm.replay import bind_mutation_backend

    bind_mutation_backend(provider, settings.mutation_backend)
    import subprocess

    readiness = Readiness(target, output, settings)
    full_started = time.perf_counter()
    image_command = [
        "docker",
        "image",
        "inspect",
        "--format",
        "{{.Id}}",
        image_for_backend(settings.mutation_backend),
    ]
    try:
        image = subprocess.run(
            image_command,
            check=True,
            capture_output=True,
            text=True,
            timeout=30,
        ).stdout.strip()
    except (OSError, subprocess.SubprocessError) as error:
        raise readiness.block(
            "execution_image",
            "Docker could not inspect the required mutation image.",
            "Wake Docker Desktop, enable Ubuntu WSL Integration, run 'docker info' "
            "and confirm the configured mutation image is installed. "
            "Retry with a fresh output directory.",
        ) from error
    try:
        BackendRegistry(
            resource_path(f"docs/verification/{settings.mutation_backend}-enablement.json")
        ).require(settings.mutation_backend, backend_version(settings.mutation_backend), image)
    except (ValueError, OSError) as error:
        raise readiness.block(
            "backend_certification",
            "Backend certification does not match this execution image.",
            "Use the certified implementation and image, or complete backend certification. "
            "Retry with a fresh output directory.",
        ) from error
    readiness.passed("execution_image", {"image_id": image, "command": image_command})
    try:
        image_runtime = inspect_runtime(image, settings)
    except (ValueError, OSError, subprocess.SubprocessError) as error:
        raise readiness.block(
            "project_environment",
            "Execution environment could not be measured.",
            "Check Docker and the certified image. Retry with a fresh output directory.",
        ) from error
    readiness.data["environment"] = image_runtime
    try:
        readiness.data["project"] = prepare_metadata(
            target, readiness.data["project"], image, image_runtime, output, settings, mode=mode
        )
    except (ValueError, RuntimeError, OSError, subprocess.SubprocessError) as error:
        raise readiness.block(
            "project_metadata",
            str(error),
            "Inspect metadata-preparation.json. Prepare offline build dependencies in live mode; "
            "replay requires matching saved metadata. Retry with a fresh output directory.",
        ) from error
    readiness.data["preparation"] = preparation_plan(
        target,
        readiness.data["project"],
        extras=settings.preparation_extras,
        install_target=settings.preparation_install_target,
        requirement_files=settings.preparation_requirement_files,
        toolchain={
            name: version
            for name, version in image_runtime["packages"].items()
            if name.lower().replace("_", "-")
            in {"pytest", "coverage", "packaging", "cosmic-ray", "mutmut", "pip"}
        },
    )
    if readiness.data["preparation"]["blockers"]:
        raise readiness.block(
            "dependency_preparation",
            "Required dependency preparation inputs remain unresolved.",
            "Inspect preparation.blockers in readiness.json "
            "and resolve declarations before retrying.",
        )
    problems = assess_environment(
        readiness.data["project"], image_runtime, plan=readiness.data["preparation"]
    )
    needs_package = readiness.data["preparation"]["package"]["enabled"]
    if problems or needs_package:
        readiness.data["environment_problems"] = problems
        readiness.data["initial_environment_problems"] = list(problems)
        if all(problem["kind"] != "python_constraint" for problem in problems):
            try:
                binding = prepare_environment(
                    target,
                    readiness.data["preparation"],
                    image,
                    image_runtime,
                    output,
                    settings,
                    mode=mode,
                )
            except (ValueError, RuntimeError, OSError, subprocess.SubprocessError) as error:
                raise readiness.block(
                    "dependency_preparation",
                    str(error),
                    "Inspect dependency-acquisition and prepared-environment evidence. "
                    "Retry with a fresh output directory.",
                ) from error
            if binding is not None:
                image = binding["image_id"]
                image_runtime = binding["runtime"]
                readiness.data["prepared_environment"] = {
                    key: value for key, value in binding.items() if key != "runtime"
                }
                readiness.data["environment"] = image_runtime
                problems = assess_environment(
                    readiness.data["project"], image_runtime, plan=readiness.data["preparation"]
                )
                readiness.data["environment_problems"] = problems
            elif needs_package and not problems:
                raise readiness.block(
                    "project_installation",
                    "Packaged target requires a certified editable environment.",
                    "Inspect preparation blockers or prepare a matching environment in live mode. "
                    "Replay requires its intact cached binding.",
                )
    if problems:
        names = ", ".join(sorted({problem["name"] for problem in problems}))
        raise readiness.block(
            "project_environment",
            f"Declared requirements are not satisfied for {names}.",
            "Inspect environment_problems in readiness.json. Prepare a compatible certified "
            "test environment and retry with a fresh output directory.",
        )
    readiness.passed("project_environment", {"python": image_runtime["python"]})
    readiness.data["not_assessed"].remove("Project Python version constraints")
    readiness.save()
    try:
        analysis = analyze(
            target,
            output / "analysis",
            settings,
            trusted_dev=True,
            as_of=as_of,
            top_n=top_n,
            executor=IsolatedExecutor(output / "isolated-analysis", image=image),
        )
    except (ValueError, OSError, RuntimeError, subprocess.SubprocessError) as error:
        raise readiness.block(
            "analysis_preflight",
            "Isolated analysis/preflight could not complete.",
            "Inspect the analysis and isolated-analysis evidence. Check Docker and the "
            "repository's declared test dependencies. Retry with a fresh output directory.",
        ) from error
    readiness.record_analysis(analysis, image_runtime, readiness.data["preparation"])
    if analysis["status"] != "analysis_complete":
        raise readiness.block(
            "analysis_preflight",
            readiness.analysis_failure(analysis),
            "Inspect analysis/report.json and its artifacts. Check declared test dependencies "
            "and upstream pytest configuration. Retry with a fresh output directory.",
        )
    readiness.passed("analysis_preflight", {"report": "analysis/report.json"})
    functions = scan_repository(target, settings, analysis["testability_patterns"])
    by_id = {f.function_id: f for f in functions}
    ranked = analysis["ranked"]
    ordering = (
        sorted(ranked, key=lambda r: (-r["coverage_gap"], r["function_id"]))
        if method == "TF-R"
        else ranked
    )
    from testforge.analysis.scope import package_scope

    try:
        scope = package_scope(target)
    except (ValueError, OSError) as error:
        raise readiness.block(
            "selection_scope",
            str(error),
            "Check package declarations and retry with a fresh output directory.",
        ) from error
    automatic = [
        row
        for row in ordering
        if any(
            Path(row["function_id"].split("::", 1)[0]).is_relative_to(Path(root))
            for root in scope["roots"]
        )
    ]
    selected = (
        function_ids
        if function_ids is not None
        else [r["function_id"] for r in automatic[: top_n or settings.top_n]]
    )
    readiness.data["selection"] = {
        "scope": scope,
        "mode": "explicit" if function_ids is not None else "automatic",
        "ranked": ordering,
        "selected_function_ids": selected,
        "outside_automatic_scope": [row["function_id"] for row in ordering if row not in automatic],
    }
    readiness.save()
    eligible = {r["function_id"] for r in ranked}
    if not selected or len(selected) != len(set(selected)) or set(selected) - eligible:
        raise readiness.block(
            "selection",
            "Select unique eligible functions.",
            "Inspect analysis/report.json for eligible IDs "
            "and retry with a fresh output directory.",
        )
    selected = order_selection([RankedRisk.model_validate(row) for row in ranked], selected, method)
    measurements = {
        key: FunctionCoverage.model_validate(value)
        for key, value in analysis["baseline"]["functions"].items()
    }
    readiness.passed("selection", {"function_ids": selected})
    readiness.ready()
    protected = snapshot(target)
    run_id = str(uuid4())
    store = RunStore(output / "run.sqlite")
    started = full_started
    states: list[FunctionState] = []
    events: list[dict[str, Any]] = []
    report: dict[str, Any] = {
        "schema_v": 2,
        "run_id": run_id,
        "generation_policy_hash": generation_policy_hash(),
        "method": method,
        "mode": mode,
        "execution_mode": "docker isolated",
        "mutation_backend": settings.mutation_backend,
        "mutation_backend_version": backend_version(settings.mutation_backend),
        "operator_policy_hash": hashlib.sha256(
            Path(__file__).parents[1].joinpath("mutation/operators.py").read_bytes()
        ).hexdigest(),
        "image_id": image,
        "effective_config": settings.model_dump(),
        "config_hash": settings.config_hash,
        "selected_function_ids": selected,
        "selection": readiness.data["selection"],
        "model": model,
        "provider": provider_name,
        "status": "running",
        "functions": [],
        "network_calls": 0,
        "mutation_health": {},
    }

    def emit(
        kind: EventType,
        node: str,
        value: Any,
        *,
        state: FunctionState | None = None,
        reason: ReasonCode | None = None,
        decision: str = "",
    ) -> str:
        if state is not None and state.function_id in report["mutation_health"]:
            health = report["mutation_health"][state.function_id]
            if kind == EventType.MUTATION_CANARY_CHECKED:
                health["canary_seconds"] += value["execution"]["duration_s"]
                health["canaries"].append(
                    {key: value[key] for key in ("name", "expected", "actual")}
                )
            elif kind == EventType.MUTATION_EARLY_STOP:
                health["early_stop_deferred"] += value["counts"].get("UNRUN", 0)
        ref = put_json(output / "artifacts", clean(value, credentials))
        event = Event(
            run_id=run_id,
            function_id=state.function_id if state else None,
            attempt_id=state.attempts[-1].attempt_id if state and state.attempts else None,
            node=node,
            event=kind,
            ts=datetime.now(UTC),
            config_hash=settings.config_hash,
            tool_sha=analysis["tool_sha"],
            decision=decision,
            reason_code=reason,
            evidence=[ref],
            mutation_backend=settings.mutation_backend,
            mutation_backend_version=backend_version(settings.mutation_backend),
            counters=state.counters if state else Counters(),
        )
        data = event.model_dump(mode="json")
        events.append(data)
        store.save("events", run_id, data)
        if state:
            for position, current_state in enumerate(states):
                if current_state.function_id == state.function_id:
                    states[position] = state
                    break
            store.save(
                "functions",
                run_id,
                clean(state.model_dump(mode="json"), credentials),
                state.function_id,
            )
            for attempt in state.attempts:
                store.save(
                    "attempts",
                    run_id,
                    clean(attempt.model_dump(mode="json"), credentials),
                    state.function_id,
                    attempt.attempt_id,
                )
        if kind == EventType.LLM_CALL:
            store.save(
                "llm_calls", run_id, clean(value, credentials), state.function_id if state else None
            )
        with (output / "events.jsonl").open("a") as stream:
            stream.write(event.model_dump_json() + "\n")
        store.save(
            "runs", run_id, {**report, "functions": [s.model_dump(mode="json") for s in states]}
        )
        return ref

    emit(EventType.RUN_STARTED, "generation", report)
    emit(EventType.PREFLIGHT_OK, "preflight", analysis["preflight"])
    try:
        with SqliteSaver.from_conn_string(str(output / "checkpoints.sqlite")) as saver:
            for index, identity in enumerate(selected):
                function = by_id[identity]
                state = FunctionState(
                    function_id=identity,
                    source_hash=function.source_hash,
                    method=method,
                    risk=RankedRisk.model_validate(
                        next(r for r in ranked if r["function_id"] == identity)
                    ),
                    baseline=measurements[identity].model_copy(deep=True),
                    baseline_test_statuses=analysis["baseline"]["execution"]["tests"],
                    mutation_target=settings.tau,
                )
                states.append(state)
                report["mutation_health"][identity] = {
                    "schema_v": 1,
                    "set_requests": 0,
                    "set_hits": 0,
                    "matrix_requests": 0,
                    "matrix_hits": 0,
                    "matrix_uses": 0,
                    "canaries": [],
                    "canary_seconds": 0.0,
                    "early_stop_deferred": 0,
                    "worker_seconds": None,
                    "setup_seconds": None,
                    "selected_test_count": None,
                    "full_test_count": len(analysis["baseline"]["execution"]["tests"]),
                    "mutation_backend": settings.mutation_backend,
                    "mutation_backend_version": backend_version(settings.mutation_backend),
                }
                store.save("functions", run_id, state.model_dump(mode="json"), identity)
                state.run_prior_calls = sum(s.counters.llm_calls for s in states[:-1])
                state.run_prior_tokens = sum(
                    s.counters.input_tokens + s.counters.output_tokens for s in states[:-1]
                )
                prior_seconds = sum(s.counters.mutation_seconds for s in states[:-1])
                environment_failed = bool(report.get("invalid_execution")) or any(
                    earlier.reason_code == ReasonCode.ESCALATE_ENVIRONMENT
                    for earlier in states[:-1]
                )
                if (
                    environment_failed
                    or (
                        settings.max_llm_calls is not None
                        and state.run_prior_calls >= settings.max_llm_calls
                    )
                    or (
                        settings.max_total_tokens is not None
                        and state.run_prior_tokens >= settings.max_total_tokens
                    )
                    or (
                        settings.max_mutation_seconds is not None
                        and prior_seconds >= settings.max_mutation_seconds
                    )
                ):
                    state.status = FunctionStatus.SKIPPED
                    state.reason_code = (
                        ReasonCode.ESCALATE_ENVIRONMENT
                        if environment_failed
                        else ReasonCode.SKIP_BUDGET
                    )
                    emit(
                        EventType.FUNCTION_FINISHED,
                        "budget",
                        state.model_dump(),
                        state=state,
                        reason=state.reason_code,
                        decision="skip",
                    )
                    continue
                mutation = None
                execution = None
                observed_matrix = None
                selected_tests: tuple[str, ...] = ()
                function_started = time.perf_counter()
                state.status = FunctionStatus.RUNNING
                try:
                    with WarmContainer(
                        target, settings, output / f"function-{index}", image=image
                    ) as sandbox:
                        execution = ObservedIsolatedSession(sandbox)
                        # Carry accepted tests append-only across selected functions.
                        for earlier in states[:-1]:
                            for relative in earlier.accepted_tests:
                                execution.add_test(relative, (output / relative).read_text())
                        current_tests = list(analysis["baseline"]["execution"]["tests"])
                        measurement = measurements[identity]
                        selected_tests = select_tests(
                            current_tests,
                            measurement.tests,
                            [path for earlier in states[:-1] for path in earlier.accepted_tests],
                            sorted({node.split("::")[0] for node in measurement.tests}),
                        )
                        report["mutation_health"][identity].update(set_requests=None, set_hits=None)
                        mutation = MutationOrchestrator(settings).start_session(
                            execution, function, cache_directory or output / "mutation-cache"
                        )
                        observed_matrix = ObservedKillMatrix(mutation.matrix)
                        mutation.matrix = observed_matrix
                        report["mutation_health"][identity].update(
                            set_requests=int(settings.mutation_backend == "cosmic-ray"),
                            set_hits=int(mutation.set_cache_hit),
                            setup_seconds=mutation.setup_seconds,
                        )
                        if settings.max_mutation_seconds is not None:
                            mutation.settings = settings.model_copy(
                                update={
                                    "max_mutation_seconds": max(
                                        0.0, settings.max_mutation_seconds - prior_seconds
                                    )
                                }
                            )
                        mutation.observe = lambda kind, payload, reason: emit(
                            EventType(kind),
                            "mutation_sanity",
                            payload,
                            state=states[-1],
                            reason=reason,
                            decision="stop" if reason else "",
                        )
                        baseline = None
                        baseline_ref = None
                        # Approved Day 4 clarification: no pre-bootstrap score exists.
                        if measurement.covered_lines or measurement.covered_branches:
                            baseline = mutation.evaluate(selected_tests, final=True, early=False)
                            mutation.commit(baseline)
                            state.counters.mutation_seconds = mutation.seconds
                            state.counters.wall_seconds = time.perf_counter() - function_started
                            state.mutation_baseline = baseline.model_copy(deep=True)
                            state.mutation_current = baseline
                            state.mutation_status = "measured"
                            state.survivors = [
                                r.mutant.mutant_key
                                for r in baseline.results
                                if r.status == "SURVIVED"
                            ]
                            baseline_ref = emit(
                                EventType.MUTATION_COMPLETED,
                                "mutation_baseline",
                                baseline.model_dump(),
                                state=state,
                            )
                        readiness.data.setdefault("mutation_readiness", {})[identity] = {
                            "status": "measured" if baseline is not None else "unavailable",
                            "reason": "Existing selected tests measured before generation"
                            if baseline is not None
                            else "Initially uncovered function requires coverage bootstrap",
                            "evidence": baseline_ref,
                            "selected_tests": selected_tests,
                            "mutant_keys": [row.mutant.mutant_key for row in baseline.results]
                            if baseline is not None
                            else [],
                            "mutation_seconds": mutation.seconds,
                            "image_id": image,
                            "backend": settings.mutation_backend,
                        }
                        readiness.save()
                        runtime = TFRuntime(
                            original=target,
                            workspace=target,
                            output=output,
                            function=function,
                            functions=functions,
                            measurements=measurements,
                            settings=settings,
                            provider=provider,
                            model=model,
                            provider_name=provider_name,
                            credentials=credentials,
                            emit=emit,
                            run_id=run_id,
                            sample_index=sample_index,
                        )
                        runtime.started = function_started
                        runtime.execution, runtime.mutation, runtime.selected_tests = (
                            execution,
                            mutation,
                            selected_tests,
                        )
                        raw = baseline.scores().raw if baseline is not None else None
                        runtime.stop_for_budget(state)
                        if state.phase == "finish":
                            state = runtime.finish(state)
                        elif raw is not None and raw >= settings.tau:
                            state = runtime.finish(state)
                        else:
                            graph = build_graph(
                                {
                                    name: getattr(runtime, name)
                                    for name in (
                                        "writer",
                                        "validate",
                                        "autofix",
                                        "critic",
                                        "finish",
                                    )
                                },
                                settings,
                                saver,
                            )
                            with tracing_context(enabled=False):
                                result = graph.invoke(
                                    {"state": state.model_dump(mode="json")},
                                    config={
                                        "configurable": {"thread_id": f"{run_id}:{identity}"},
                                        "recursion_limit": settings.max_attempts * 10 + 10,
                                        "callbacks": [],
                                    },
                                )
                            state = FunctionState.model_validate(result["state"])
                        states[-1] = state
                        for attempt in state.attempts:
                            if attempt.kept and attempt.writer and attempt.generated_path:
                                destination = output / attempt.generated_path
                                destination.parent.mkdir(exist_ok=True)
                                destination.write_text(attempt.writer.test_code)
                                store.save_evidence(
                                    "tests",
                                    run_id,
                                    identity,
                                    attempt.generated_path,
                                    attempt.model_dump(),
                                )
                        if state.mutation_current:
                            for row in state.mutation_current.results:
                                store.save_evidence(
                                    "mutants",
                                    run_id,
                                    identity,
                                    row.mutant.mutant_key,
                                    row.model_dump(),
                                )
                except Exception as error:
                    state = states[-1]
                    if "Replay cache miss" in str(error):
                        report["replay_missing"] = True
                        report["error"] = str(error)
                    if str(error).startswith("INVALID:"):
                        report["invalid_execution"] = True
                    state.status = FunctionStatus.ESCALATED
                    state.phase = "finish"
                    message = str(error)
                    state.reason_code = (
                        ReasonCode.ERROR_CANARY_FAILED
                        if "ERROR_CANARY_FAILED" in message
                        else ReasonCode.ERROR_FLAKY_BASELINE
                        if "ERROR_FLAKY_BASELINE" in message
                        else ReasonCode.ESCALATE_ENVIRONMENT
                    )
                    if state.mutation_baseline is None:
                        readiness.data.setdefault("mutation_readiness", {})[identity] = {
                            "status": "blocked",
                            "reason": state.reason_code.value,
                            "selected_tests": selected_tests if execution is not None else [],
                            "image_id": image,
                            "backend": settings.mutation_backend,
                        }
                        readiness.save()
                    emit(
                        EventType.ESCALATED,
                        "environment",
                        {"error": message},
                        state=state,
                        reason=state.reason_code,
                        decision="stop",
                    )
                    emit(
                        EventType.FUNCTION_FINISHED,
                        "environment",
                        state.model_dump(),
                        state=state,
                        reason=state.reason_code,
                        decision="finish",
                    )
                finally:
                    for attempt in state.attempts:
                        if attempt.kept and attempt.writer and attempt.generated_path:
                            destination = output / attempt.generated_path
                            destination.parent.mkdir(exist_ok=True)
                            destination.write_text(attempt.writer.test_code)
                    health = report["mutation_health"][identity]
                    health["wall_seconds"] = time.perf_counter() - function_started
                    if execution is not None and execution.complete_telemetry:
                        health["test_seconds"] = execution.execution_seconds
                    if mutation:
                        state.counters.mutation_seconds = mutation.seconds
                        health.update(
                            matrix_requests=observed_matrix.lookup_requests
                            if observed_matrix
                            else None,
                            matrix_hits=observed_matrix.lookup_hits if observed_matrix else None,
                            matrix_uses=mutation.cache_hits,
                            selected_test_count=len(mutation.selected_test_ids) or None,
                            mutation_seconds=mutation.seconds,
                        )
                        if execution is not None and execution.complete_telemetry:
                            health["worker_seconds"] = (
                                execution.execution_seconds
                                + mutation.seconds
                                + health["canary_seconds"]
                            )
                        if mutation.selected_test_ids:
                            generated_ids = {
                                test
                                for test in mutation.selected_test_ids
                                if test.split("::")[0].startswith("generated/")
                            }
                            health["full_test_count"] = len(
                                set(analysis["baseline"]["execution"]["tests"]) | generated_ids
                            )
                        if not mutation.selected_test_ids and any(s.accepted_tests for s in states):
                            health["full_test_count"] = None
                        native_records = [
                            json.loads(path.read_text())["record"]
                            for path in (output / f"function-{index}").glob("result-*.json")
                        ]
                        health["native_work_items"] = len(native_records)
                        health["errors"] = sum(row["status"] == "ERROR" for row in native_records)
                        health["timeouts"] = sum(
                            row["status"] == "TIMEOUT" for row in native_records
                        )
                        health["retries"] = sum(row["retries"] for row in native_records)
                        mutation.close()
                    states[-1] = state
                    store.save("functions", run_id, state.model_dump(mode="json"), identity)
        invariants = check_invariants(
            states, selected, snapshot(target) == protected, settings, events, output / "artifacts"
        )
        for name, passed in invariants.items():
            emit(EventType.INVARIANT_CHECKED, "invariants", {"invariant": name, "passed": passed})
        report["invariants"] = invariants
        report["status"] = (
            "INVALID"
            if not all(invariants.values()) or report.get("invalid_execution")
            else "failed"
            if report.get("replay_missing")
            else "completed"
        )
    finally:
        report["functions"] = [s.model_dump(mode="json") for s in states]
        report["network_calls"] = sum(s.network_calls for s in states)
        report["counters"] = Counters(
            llm_calls=sum(s.counters.llm_calls for s in states),
            input_tokens=sum(s.counters.input_tokens for s in states),
            output_tokens=sum(s.counters.output_tokens for s in states),
            mutation_seconds=sum(s.counters.mutation_seconds for s in states),
            wall_seconds=time.perf_counter() - started,
        ).model_dump()
        patch = "".join(
            new_file_patch(a.generated_path, a.writer.test_code)
            for s in states
            for a in s.attempts
            if a.kept and a.generated_path and a.writer
        )
        report["readiness_artifact"] = put_json(
            output / "artifacts", clean(readiness.data, credentials)
        )
        (output / "generated.patch").write_text(patch)
        (output / "report.json").write_text(json.dumps(clean(report, credentials), indent=2))
        emit(EventType.RUN_FINISHED, "generation", report)
        store.save("runs", run_id, clean(report, credentials))
        store.close()
    from testforge.store.derived import rebuild_views

    rebuild_views(output, import_analysis=True)
    return report
