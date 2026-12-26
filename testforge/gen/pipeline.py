"""Day 2 generation/repair on trusted demos; mutation remains explicitly unavailable."""

import ast
import json
import re
import shutil
import tempfile
import time
from collections.abc import Callable
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Literal
from uuid import uuid4

from langgraph.checkpoint.sqlite import SqliteSaver
from langsmith import tracing_context

from testforge.analysis.baseline import FunctionCoverage
from testforge.analysis.pipeline import analyze
from testforge.analysis.risk import RankedRisk
from testforge.analysis.scanner import FunctionRef, scan_repository
from testforge.core.config import Settings
from testforge.core.events import Event, EventType
from testforge.core.models import Counters, FunctionState, FunctionStatus
from testforge.core.reasons import ReasonCode
from testforge.exec.autofix import autofix
from testforge.exec.classifier import FailureEvidence, classify
from testforge.exec.sandbox import TestExecutor, run_tests, snapshot
from testforge.exec.validity import validate_candidate
from testforge.gen.context import build_context
from testforge.gen.contracts import test_label
from testforge.gen.critic import diagnose
from testforge.gen.gain import coverage_gain
from testforge.gen.llm.provider import BudgetExceeded, LLMProvider, ProviderError, digest
from testforge.gen.policy_identity import generation_policy_hash
from testforge.gen.redaction import normalize_evidence, redact
from testforge.gen.writer import CallRecord, InvalidModelOutput, write
from testforge.graph.build import build_graph
from testforge.graph.nodes import finish_update, writer_update
from testforge.graph.routing import route
from testforge.store.artifacts import put_json
from testforge.store.db import RunStore
from testforge.store.patches import new_file_patch


def clean(value: Any, credentials: tuple[str, ...]) -> Any:
    """Redact strings recursively before artifact/checkpoint persistence."""
    if isinstance(value, str):
        return normalize_evidence(redact(value, credentials))
    if isinstance(value, dict):
        return {k: clean(v, credentials) for k, v in value.items()}
    if isinstance(value, list):
        return [clean(v, credentials) for v in value]
    return value


class FunctionRuntime:
    """Explicit effect dependencies for one selected function, never global state."""

    def __init__(
        self,
        *,
        original: Path,
        workspace: Path,
        output: Path,
        function: FunctionRef,
        functions: list[FunctionRef],
        measurements: dict[str, FunctionCoverage],
        settings: Settings,
        provider: LLMProvider,
        model: str,
        provider_name: Literal["groq", "gemini"],
        credentials: tuple[str, ...],
        emit: Callable[..., str],
        run_id: str,
        sample_index: int,
        executor: TestExecutor | None = None,
    ):
        self.original, self.workspace, self.output = original, workspace, output
        self.function, self.functions, self.measurements = function, functions, measurements
        self.settings, self.provider, self.model = settings, provider, model
        self.provider_name, self.credentials, self.emit = provider_name, credentials, emit
        self.run_id, self.sample_index = run_id, sample_index
        self.execution: TestExecutor = executor or run_tests
        self.started = time.perf_counter()
        module = Path(function.file_path).with_suffix("").as_posix().replace("/", "_")
        self.filename = (
            "test_" + re.sub(r"\W", "_", module + "__" + function.qualified_name) + ".py"
        )
        self.context = build_context(original, function, settings, credentials=credentials)
        self.local_modules = {
            Path(f.file_path)
            .parts[1 if Path(f.file_path).parts[0] == "src" else 0]
            .removesuffix(".py")
            for f in functions
        }

    def event(
        self,
        state: FunctionState,
        kind: EventType,
        node: str,
        value: Any,
        reason: ReasonCode | None = None,
        decision: str = "",
    ) -> str:
        state.counters.wall_seconds = time.perf_counter() - self.started
        return self.emit(kind, node, value, state=state, reason=reason, decision=decision)

    def recorder(self, state: FunctionState) -> Callable[[CallRecord], None]:
        def record(call: CallRecord) -> None:
            response = call.response
            actual = call.network_calls
            historical = (
                len(response.transport_attempts) or 1 if response else len(call.transport_attempts)
            )
            state.counters.llm_calls += historical
            state.network_calls += actual
            if response:
                state.counters.input_tokens += response.input_tokens
                state.counters.output_tokens += response.output_tokens
                state.sampled_attempt_tokens_estimated |= response.estimated
            state.replay_hits += int(call.cache_hit)
            payload = call.model_dump(mode="json")
            attempts = response.transport_attempts if response else call.transport_attempts
            payload["transport_retry_count"] = max(0, len(attempts) - 1)
            latency = 0.0
            for transport in attempts:
                elapsed = transport.get("latency_seconds", 0)
                if isinstance(elapsed, int | float):
                    latency += float(elapsed)
            payload["latency_seconds"] = response.latency_seconds if response else latency
            payload["prompt_hash"] = digest(call.request.messages)
            payload["response_hash"] = digest(response.content) if response else None
            self.event(state, EventType.LLM_CALL, call.request.role, payload)

        return record

    def label(self, output: Any) -> Literal["SPEC_GROUNDED", "CHARACTERISATION"]:
        bases = set()
        if self.function.docstring:
            bases.add("docstring")
        node = ast.parse(self.function.source).body[0]
        if isinstance(node, ast.FunctionDef | ast.AsyncFunctionDef):
            args = node.args.posonlyargs + node.args.args + node.args.kwonlyargs
            if node.returns is not None or any(a.annotation is not None for a in args):
                bases.add("type_hint")
        if self.context.call_sites:
            bases.add("call_site")
        return test_label(output, bases)

    def stop_for_budget(self, state: FunctionState) -> None:
        calls = state.run_prior_calls + state.counters.llm_calls
        tokens = state.run_prior_tokens + state.counters.input_tokens + state.counters.output_tokens
        if (self.settings.max_llm_calls is not None and calls >= self.settings.max_llm_calls) or (
            self.settings.max_total_tokens is not None and tokens >= self.settings.max_total_tokens
        ):
            state.phase = "finish"
            state.reason_code = ReasonCode.SKIP_BUDGET

    def writer(self, state: FunctionState) -> FunctionState:
        self.context = build_context(
            self.original, self.function, self.settings, state.feedback, self.credentials
        )
        previous = state.attempts[-1] if state.attempts else None
        repair_parent = (
            previous.attempt_id
            if previous is not None
            and previous.failure is not None
            and (previous.critic is not None or previous.failure.category == "SAFETY_BLOCK")
            else None
        )
        attempt_id = f"{state.function_id}:{len(state.attempts) + 1}"
        state = writer_update(state, None, attempt_id)
        state.context_artifact = self.event(
            state,
            EventType.ATTEMPT_STARTED,
            "writer",
            {
                "context": self.context.model_dump(),
                "attempt_number": len(state.attempts),
                "repair_lineage_schema_v": 1,
                "repair_of_attempt_id": repair_parent,
            },
        )
        try:
            output = write(
                self.provider,
                self.context,
                self.settings,
                self.model,
                self.provider_name,
                self.sample_index
                + (len(state.attempts) - 1) * (self.settings.llm_json_retries + 1),
                self.recorder(state),
            )
        except BudgetExceeded:
            state.phase = "finish"
            state.reason_code = ReasonCode.SKIP_BUDGET
            return state
        except ProviderError:
            state.status = FunctionStatus.ESCALATED
            state.reason_code = ReasonCode.ESCALATE_ENVIRONMENT
            state.phase = "finish"
            return state
        except InvalidModelOutput as error:
            state.attempts[-1].failure = FailureEvidence(
                category="UNKNOWN", reason=ReasonCode.FAIL_UNKNOWN, message=str(error)
            )
            state.feedback = str(error)
            self.stop_for_budget(state)
            return state
        state.attempts[-1].writer = output
        state.attempts[-1].label = self.label(output)
        state.phase = "validate"
        self.stop_for_budget(state)
        return state

    def validate(self, state: FunctionState) -> FunctionState:
        attempt = state.attempts[-1]
        assert attempt.writer is not None
        result = validate_candidate(
            self.workspace,
            attempt.writer.test_code,
            self.filename,
            self.settings,
            executor=self.execution,
        )
        safety = result.safety
        self.event(
            state,
            EventType.SAFETY_CHECKED,
            "safety_gate",
            safety.model_dump(),
            safety.reason,
            "block" if safety.blocked else "warn" if safety.warnings else "",
        )
        for execution in ([result.collection] if result.collection else []) + result.executions:
            self.event(state, EventType.TEST_EXECUTED, "validity", execution.model_dump())
        attempt.validity_artifact = self.event(
            state,
            EventType.VALIDITY_CHECKED,
            "validity",
            result.model_dump(),
            result.reason if not result.valid else None,
            "reject" if not result.valid else "",
        )
        attempt.valid = result.valid
        state.phase = "routed"
        if result.valid:
            state.reason_code = None
            paths = [p for p in ("tests", "test") if (self.workspace / p).is_dir()]
            if not paths:
                paths = [p.name for p in self.workspace.glob("test_*.py")]
            paths.append("generated")
            combined = self.execution(
                self.workspace,
                paths,
                self.settings.test_timeout_s,
                candidate=(self.filename, attempt.writer.test_code),
                settings=self.settings,
            )
            self.event(state, EventType.TEST_EXECUTED, "combined_suite", combined.model_dump())
            original_failures = {
                t for t, s in state.baseline_test_statuses.items() if s == "failed"
            }
            unexpected = {t for t, s in combined.tests.items() if s == "failed"} - original_failures
            if (
                combined.returncode not in (0, 1)
                or combined.timed_out
                or not combined.protected_unchanged
                or combined.writes_blocked
                or unexpected
            ):
                attempt.valid = False
                attempt.failure = FailureEvidence(
                    category="UNKNOWN",
                    reason=ReasonCode.FAIL_UNKNOWN,
                    message="Combined suite introduced failures or violated execution checks",
                )
            else:
                lines, branches = coverage_gain(
                    self.function, self.measurements[state.function_id], combined
                )
                attempt.new_lines, attempt.new_branches = lines, branches
                attempt.kept = state.method == "B" or bool(lines or branches)
                self.event(
                    state,
                    EventType.GAIN_MEASURED,
                    "gain",
                    {
                        "method": state.method,
                        "new_lines": lines,
                        "new_branches": branches,
                        "mutation_status": "unavailable",
                        "acceptance_scope": "validity_only"
                        if state.method == "B"
                        else "coverage_only",
                    },
                )
                if attempt.kept:
                    dest = self.workspace / "generated" / self.filename
                    dest.parent.mkdir(exist_ok=True)
                    dest.write_text(attempt.writer.test_code)
                    state.accepted_tests.append("generated/" + self.filename)
                    for function in self.functions:
                        measurement = self.measurements[function.function_id]
                        new_lines, new_branches = coverage_gain(function, measurement, combined)
                        measurement.covered_lines = sorted(
                            set(measurement.covered_lines) | set(new_lines)
                        )
                        measurement.covered_branches = sorted(
                            set(measurement.covered_branches) | set(new_branches)
                        )
                        measurement.missing_lines = sorted(
                            set(measurement.missing_lines) - set(new_lines)
                        )
                        measurement.missing_branches = sorted(
                            set(measurement.missing_branches) - set(new_branches)
                        )
                        covered = len(measurement.covered_lines) + len(measurement.covered_branches)
                        total = (
                            covered
                            + len(measurement.missing_lines)
                            + len(measurement.missing_branches)
                        )
                        measurement.coverage_gap = 1 - covered / total if total else 1
                    reason = ReasonCode.ACCEPT_MARGINAL_GAIN if state.method == "C" else None
                    self.event(
                        state,
                        EventType.TEST_ACCEPTED,
                        "gain",
                        attempt.model_dump(),
                        reason,
                        "accept" if reason else "",
                    )
                else:
                    state.reason_code = ReasonCode.REJECT_NO_GAIN
                    self.event(
                        state,
                        EventType.TEST_REJECTED,
                        "gain",
                        attempt.model_dump(),
                        ReasonCode.REJECT_NO_GAIN,
                        "reject",
                    )
                return state
        if not attempt.valid:
            if attempt.failure is None:
                attempt.failure = FailureEvidence.model_validate(
                    clean(
                        classify(result, self.function, self.local_modules).model_dump(),
                        self.credentials,
                    )
                )
            failure = attempt.failure
            self.event(
                state,
                EventType.FAILURE_CLASSIFIED,
                "classify",
                failure.model_dump(),
                failure.reason,
                "route",
            )
            if failure.category == "IMPORT_ERROR_THIRD_PARTY":
                state.status = FunctionStatus.ESCALATED
                state.reason_code = ReasonCode.ESCALATE_ENVIRONMENT
                state.phase = "finish"
            elif failure.category == "SAFETY_BLOCK":
                state.feedback = failure.model_dump_json()
        return state

    def autofix(self, state: FunctionState) -> FunctionState:
        attempt = state.attempts[-1]
        assert attempt.writer is not None
        fixed = autofix(attempt.writer.test_code, self.context.import_statement)
        attempt.autofix_changes = fixed.changes or ["No permitted mechanical repair available"]
        if fixed.changed:
            attempt.writer.test_code = fixed.code
            attempt.label = self.label(attempt.writer)
            attempt.failure = None
            state.phase = "validate"
            self.event(
                state,
                EventType.AUTOFIX_APPLIED,
                "autofix",
                fixed.model_dump(),
                state.reason_code or ReasonCode.REJECT_INVALID,
                "retry",
            )
        else:
            state.phase = "routed"
            state.reason_code = (
                attempt.failure.reason if attempt.failure else ReasonCode.REJECT_INVALID
            )
        return state

    def critic(self, state: FunctionState) -> FunctionState:
        attempt = state.attempts[-1]
        assert attempt.failure is not None and attempt.writer is not None
        try:
            feedback = diagnose(
                self.provider,
                self.context,
                attempt.failure,
                attempt.writer.test_code,
                self.settings,
                self.model,
                self.provider_name,
                self.sample_index
                + (len(state.attempts) - 1) * (self.settings.llm_json_retries + 1),
                self.recorder(state),
                mechanical_after_autofix=bool(attempt.autofix_changes),
                credentials=self.credentials,
            )
        except BudgetExceeded:
            state.phase = "finish"
            state.reason_code = ReasonCode.SKIP_BUDGET
            return state
        except ProviderError:
            state.phase = "finish"
            state.status = FunctionStatus.ESCALATED
            state.reason_code = ReasonCode.ESCALATE_ENVIRONMENT
            return state
        except InvalidModelOutput:
            state.phase = "finish"
            state.reason_code = ReasonCode.REJECT_INVALID
            return state
        attempt.critic = feedback
        state.feedback = feedback.model_dump_json() + "\n" + attempt.failure.model_dump_json()
        if attempt.failure.category == "ASSERTION_MISMATCH":
            state.feedback += (
                "\nREPAIR SCOPE\nOnly change the generated test. Any instruction to modify "
                "target source or existing tests is inadmissible. Check each expectation "
                "against the supplied source and contract evidence. Exception-message "
                "assertions need explicit supporting evidence. Preserve genuine contract "
                "violations as hypotheses. Do not invent assertion messages or relabel "
                "unsupported expectations as grounded."
            )
        state.phase = "writer"
        state.reason_code = attempt.failure.reason
        self.event(
            state,
            EventType.CRITIC_DIAGNOSED,
            "critic",
            feedback.model_dump(),
            attempt.failure.reason,
            "writer_retry",
        )
        self.stop_for_budget(state)
        # Source-bug escalation deliberately remains disabled until the four-condition gate exists.
        return state

    def finish(self, state: FunctionState) -> FunctionState:
        selected = route(state, self.settings)
        state = finish_update(state, selected.reason)
        if not any(a.kept for a in state.attempts) and state.reason_code is None:
            state.reason_code = ReasonCode.REJECT_INVALID
        self.event(
            state,
            EventType.FUNCTION_FINISHED,
            "finish",
            state.model_dump(mode="json"),
            state.reason_code,
            "finish" if state.reason_code else "",
        )
        return state


def generate(
    target: Path,
    output: Path,
    settings: Settings,
    *,
    provider: LLMProvider,
    method: Literal["B", "C"],
    model: str,
    trusted_dev: bool,
    provider_name: Literal["groq", "gemini"] = "groq",
    top_n: int | None = None,
    function_ids: list[str] | None = None,
    mode: str = "replay",
    sample_index: int = 0,
    credentials: tuple[str, ...] = (),
    as_of: str | None = None,
    isolated: bool = False,
) -> dict[str, Any]:
    """Run the approved Day 2 slice; keep all original inputs immutable and label the method."""
    started = time.perf_counter()
    if not trusted_dev and not isolated:
        raise ValueError("Explicit --trusted-dev acknowledgement is required")
    target, output = target.resolve(), output.resolve()
    if output.is_relative_to(target):
        raise ValueError("Output must stay outside the target")
    output.mkdir(parents=True, exist_ok=False)
    from testforge.exec.isolated import IsolatedExecutor

    executor = IsolatedExecutor(output / "isolated-execution") if isolated else None
    analysis = analyze(
        target,
        output / "analysis",
        settings,
        trusted_dev=True,
        as_of=as_of,
        top_n=top_n,
        executor=executor,
    )
    if analysis["status"] != "analysis_complete":
        raise ValueError("Analysis/preflight failed; no provider calls made")
    selected = function_ids if function_ids is not None else analysis["selected_function_ids"]
    eligible = {r["function_id"] for r in analysis["ranked"]}
    if not selected or len(selected) != len(set(selected)) or set(selected) - eligible:
        raise ValueError("Select unique eligible function IDs from the analysis report")
    functions = scan_repository(target, settings, analysis["testability_patterns"])
    by_id = {f.function_id: f for f in functions}
    measurements = {
        identity: FunctionCoverage.model_validate(data)
        for identity, data in analysis["baseline"]["functions"].items()
    }
    protected = snapshot(target)
    run_id = str(uuid4())
    store = RunStore(output / "run.sqlite")
    report: dict[str, Any] = {
        "schema_v": 1,
        "run_id": run_id,
        "generation_policy_hash": generation_policy_hash(),
        "method": method,
        "mode": mode,
        "execution_mode": "docker isolated"
        if isolated
        else "dev mode, not safe for untrusted code",
        "model": model,
        "provider": provider_name,
        "sample_index": sample_index,
        "mutation_status": "unavailable: see docs/mutation_backlog.md",
        "source_bug_escalation": "disabled: four-condition evidence gate not implemented",
        "effective_config": settings.model_dump(),
        "config_hash": settings.config_hash,
        "selected_function_ids": selected,
        "functions": [],
        "network_calls": 0,
        "status": "running",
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
        value = clean(value, credentials)
        reference = put_json(output / "artifacts", value)
        event = Event(
            run_id=run_id,
            function_id=state.function_id if state else None,
            attempt_id=state.attempts[-1].attempt_id if state and state.attempts else None,
            node=node,
            event=kind,
            ts=datetime.now(UTC),
            config_hash=settings.config_hash,
            tool_sha=analysis["tool_sha"],
            reason_code=reason,
            decision=decision,
            evidence=[reference],
            counters=state.counters
            if state
            else Counters.model_validate(report.get("counters", {})),
        )
        payload = event.model_dump(mode="json")
        store.save("events", run_id, payload)
        if state is not None:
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
            store.save("llm_calls", run_id, value, state.function_id if state else None)
        with (output / "events.jsonl").open("a") as stream:
            stream.write(event.model_dump_json() + "\n")
        return reference

    emit(EventType.RUN_STARTED, "generation", report)
    emit(
        EventType.PREFLIGHT_OK,
        "preflight",
        {
            "analysis_report": str(output / "analysis/report.json"),
            "note": "Passed before the first provider call",
            "result": analysis["preflight"],
        },
    )
    patch: list[str] = []
    try:
        with (
            tempfile.TemporaryDirectory(prefix="testforge-day2-") as directory,
            SqliteSaver.from_conn_string(str(output / "checkpoints.sqlite")) as saver,
        ):
            workspace = Path(directory) / "repo"
            workspace.mkdir()
            for name in protected:
                dest = workspace / name
                dest.parent.mkdir(parents=True, exist_ok=True)
                shutil.copyfile(target / name, dest)
            for identity in selected:
                state = FunctionState(
                    function_id=identity,
                    source_hash=by_id[identity].source_hash,
                    method=method,
                    risk=RankedRisk.model_validate(
                        next(r for r in analysis["ranked"] if r["function_id"] == identity)
                    ),
                    baseline=measurements[identity].model_copy(deep=True),
                    baseline_test_statuses=analysis["baseline"]["execution"]["tests"],
                )
                prior_calls = sum(f["counters"]["llm_calls"] for f in report["functions"])
                prior_tokens = sum(
                    f["counters"]["input_tokens"] + f["counters"]["output_tokens"]
                    for f in report["functions"]
                )
                state.run_prior_calls = prior_calls
                state.run_prior_tokens = prior_tokens
                budget_reached = (
                    settings.max_llm_calls is not None and prior_calls >= settings.max_llm_calls
                ) or (
                    settings.max_total_tokens is not None
                    and prior_tokens >= settings.max_total_tokens
                )
                environment_failed = any(
                    f["reason_code"] == ReasonCode.ESCALATE_ENVIRONMENT for f in report["functions"]
                )
                if budget_reached or environment_failed:
                    state.status = FunctionStatus.SKIPPED
                    state.reason_code = (
                        ReasonCode.SKIP_BUDGET
                        if budget_reached
                        else ReasonCode.ESCALATE_ENVIRONMENT
                    )
                    emit(
                        EventType.FUNCTION_FINISHED,
                        "select",
                        state.model_dump(mode="json"),
                        state=state,
                        reason=state.reason_code,
                        decision="skip",
                    )
                    store.save("functions", run_id, state.model_dump(mode="json"), identity)
                    report["functions"].append(state.model_dump(mode="json"))
                    continue
                runtime = FunctionRuntime(
                    original=target,
                    workspace=workspace,
                    output=output,
                    function=by_id[identity],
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
                    executor=executor,
                )
                graph = build_graph(
                    {
                        name: getattr(runtime, name)
                        for name in ("writer", "validate", "autofix", "critic", "finish")
                    },
                    settings,
                    saver,
                )
                # Explicitly disable cloud tracing regardless of ambient host configuration.
                with tracing_context(enabled=False):
                    result = graph.invoke(
                        {"state": state.model_dump(mode="json")},
                        config={
                            "configurable": {"thread_id": f"{run_id}:{identity}"},
                            "recursion_limit": settings.max_attempts * 8 + 8,
                            "callbacks": [],
                        },
                    )
                state = FunctionState.model_validate(result["state"])
                store.save("functions", run_id, state.model_dump(mode="json"), identity)
                for attempt in state.attempts:
                    store.save(
                        "attempts",
                        run_id,
                        attempt.model_dump(mode="json"),
                        identity,
                        attempt.attempt_id,
                    )
                    if attempt.kept and attempt.writer:
                        relative = state.accepted_tests[-1]
                        dest = output / relative
                        dest.parent.mkdir(parents=True, exist_ok=True)
                        dest.write_text(attempt.writer.test_code)
                        patch.append(new_file_patch(relative, attempt.writer.test_code))
                report["functions"].append(state.model_dump(mode="json"))
                report["network_calls"] += state.network_calls
            if snapshot(target) != protected:
                raise ValueError("Target changed during generation")
        report["status"] = "completed"
    except Exception as error:
        report["status"] = "failed"
        report["error"] = redact(str(error), credentials)
        raise
    finally:
        report["wall_seconds"] = time.perf_counter() - started
        saved = {
            identity: json.loads(payload)
            for identity, payload in store.connection.execute(
                "SELECT function_id,payload FROM functions WHERE run_id=?", (run_id,)
            )
        }
        if report["status"] == "failed":
            for identity in selected:
                interrupted = (
                    FunctionState.model_validate(saved[identity])
                    if identity in saved
                    else FunctionState(
                        function_id=identity, source_hash=by_id[identity].source_hash, method=method
                    )
                )
                if interrupted.status in (FunctionStatus.QUEUED, FunctionStatus.RUNNING):
                    interrupted.status = (
                        FunctionStatus.ESCALATED if interrupted.attempts else FunctionStatus.SKIPPED
                    )
                    interrupted.phase = "finish"
                    interrupted.reason_code = ReasonCode.ESCALATE_ENVIRONMENT
                    emit(
                        EventType.FUNCTION_FINISHED,
                        "aborted_run",
                        {
                            "state": interrupted.model_dump(mode="json"),
                            "error": report.get("error"),
                        },
                        state=interrupted,
                        reason=ReasonCode.ESCALATE_ENVIRONMENT,
                        decision="finish",
                    )
                    saved[identity] = interrupted.model_dump(mode="json")
        report["functions"] = [saved[identity] for identity in selected if identity in saved]
        report["network_calls"] = sum(f["network_calls"] for f in report["functions"])
        report["counters"] = Counters(
            llm_calls=sum(f["counters"]["llm_calls"] for f in report["functions"]),
            input_tokens=sum(f["counters"]["input_tokens"] for f in report["functions"]),
            output_tokens=sum(f["counters"]["output_tokens"] for f in report["functions"]),
            wall_seconds=report["wall_seconds"],
        ).model_dump()
        report["tokens_estimated"] = any(
            f.get("sampled_attempt_tokens_estimated", False) for f in report["functions"]
        )
        (output / "generated.patch").write_text("".join(patch))
        store.save("runs", run_id, report)
        emit(EventType.RUN_FINISHED, "report", report)
        (output / "report.json").write_text(json.dumps(clean(report, credentials), indent=2) + "\n")
        store.close()
    from testforge.store.derived import rebuild_views

    rebuild_views(output, import_analysis=True)
    return report
