"""Full TF nodes reuse the Writer/provider boundary and isolated mutation session."""

from collections.abc import Callable

from testforge.core.events import EventType
from testforge.core.models import FunctionState, FunctionStatus
from testforge.core.reasons import ReasonCode
from testforge.exec.classifier import classify
from testforge.exec.isolated import IsolatedSession
from testforge.exec.validity import validate_candidate
from testforge.gen.critic import diagnose_survivor
from testforge.gen.feedback import measured_feedback
from testforge.gen.gain import coverage_gain
from testforge.gen.llm.provider import BudgetExceeded, ProviderError, digest
from testforge.gen.pipeline import FunctionRuntime
from testforge.gen.policy import (
    Observation,
    confirmed_kills,
    plateau_count,
    similarity,
    source_bug_hypothesis,
)
from testforge.gen.writer import CallRecord, InvalidModelOutput
from testforge.graph.routing import route
from testforge.mutation.policy import suspected_equivalent
from testforge.mutation.runner import GROUPS
from testforge.mutation.session import MutationSession


class TFRuntime(FunctionRuntime):
    """Keep candidate gain provisional until acceptance and final scores exact."""

    execution: IsolatedSession
    mutation: MutationSession
    selected_tests: tuple[str, ...]

    def stop_for_budget(self, state: FunctionState) -> None:
        super().stop_for_budget(state)
        limit = self.mutation.settings.max_mutation_seconds
        if limit is not None and self.mutation.seconds >= limit:
            state.phase = "finish"
            state.reason_code = ReasonCode.SKIP_BUDGET

    def recorder(self, state: FunctionState) -> Callable[[CallRecord], None]:
        parent = super().recorder(state)

        def record(call: CallRecord) -> None:
            if call.request.role == "writer" and state.attempts:
                state.attempts[-1].prompt_hash = digest(call.request.messages)
            parent(call)

        return record

    def writer(self, state: FunctionState) -> FunctionState:
        base = self.filename.removesuffix(".py").split("__attempt_")[0]
        repair_feedback = state.feedback
        state.feedback = measured_feedback(
            self.function, state, self.measurements.get(state.function_id)
        ) + ("\n" + repair_feedback if repair_feedback else "")
        try:
            state = super().writer(state)
        finally:
            state.feedback = repair_feedback
        self.filename = f"{base}__attempt_{len(state.attempts)}.py"
        state.attempts[-1].generated_path = "generated/" + self.filename
        if state.attempts[-1].writer and any(
            old.writer
            and similarity(old.writer.test_code, state.attempts[-1].writer.test_code)
            > self.settings.repetition_similarity
            for old in state.attempts[:-1]
        ):
            state.phase = "finish"
            state.reason_code = ReasonCode.STOP_REPETITION
        return state

    def validate(self, state: FunctionState) -> FunctionState:
        attempt = state.attempts[-1]
        assert attempt.writer is not None
        result = validate_candidate(
            self.original,
            attempt.writer.test_code,
            self.filename,
            self.settings,
            executor=self.execution,
        )
        self.event(
            state,
            EventType.SAFETY_CHECKED,
            "safety_gate",
            result.safety.model_dump(),
            result.safety.reason,
            "block" if result.safety.blocked else "warn" if result.safety.warnings else "",
        )
        for run in ([result.collection] if result.collection else []) + result.executions:
            self.event(state, EventType.TEST_EXECUTED, "validity", run.model_dump())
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
        if not result.valid:
            attempt.failure = classify(result, self.function, self.local_modules)
            failure = attempt.failure
            if failure.expected is not None and failure.inputs is not None and attempt.prompt_hash:
                actuals = [
                    row.failures[0]["actual"]
                    for row in result.executions
                    if row.failures
                    and row.failures[0].get("actual") is not None
                    and row.failures[0].get("expected") == failure.expected
                ]
                basis = next(
                    (a.basis for a in attempt.writer.assertions if a.basis != "none"), None
                )
                state.source_bug_observations.append(
                    Observation(
                        attempt_id=attempt.attempt_id,
                        prompt_hash=attempt.prompt_hash,
                        label=attempt.label,
                        category=failure.category,
                        inputs=failure.inputs,
                        expected=failure.expected,
                        actuals=actuals,
                        basis=basis,
                    )
                )
            self.event(
                state,
                EventType.FAILURE_CLASSIFIED,
                "classify",
                failure.model_dump(),
                failure.reason,
                "route",
            )
            if source_bug_hypothesis(state.source_bug_observations):
                state.status = FunctionStatus.ESCALATED
                state.reason_code = ReasonCode.ESCALATE_POSSIBLE_SOURCE_BUG
                state.phase = "finish"
                self.event(
                    state,
                    EventType.ESCALATED,
                    "source_bug",
                    [
                        o.model_dump()
                        for o in source_bug_hypothesis(state.source_bug_observations) or []
                    ],
                    state.reason_code,
                    "hypothesis",
                )
            elif failure.category == "IMPORT_ERROR_THIRD_PARTY":
                state.status = FunctionStatus.ESCALATED
                state.reason_code = ReasonCode.ESCALATE_ENVIRONMENT
                state.phase = "finish"
            return state
        relative = "generated/" + self.filename
        self.execution.add_test(relative, attempt.writer.test_code)
        accepted = False
        try:
            suite = tuple(dict.fromkeys([*self.selected_tests, *state.accepted_tests, relative]))
            combined = self.execution.run(list(suite), self.settings.test_timeout_s)
            self.event(state, EventType.TEST_EXECUTED, "combined_suite", combined.model_dump())
            if (
                combined.returncode
                or combined.timed_out
                or not combined.protected_unchanged
                or combined.writes_blocked
            ):
                attempt.valid = False
                state.phase = "finish"
                state.reason_code = ReasonCode.REJECT_INVALID
                return state
            lines, branches = coverage_gain(
                self.function, self.measurements[state.function_id], combined
            )
            previous = (
                {r.mutant.mutant_key: r.status for r in self.mutation.current.results}
                if self.mutation.current
                else {}
            )
            previous_snapshot = self.mutation.current
            bootstrapping = previous_snapshot is None and state.mutation_baseline is None
            if bootstrapping:
                attempt.new_lines, attempt.new_branches = lines, branches
                accepted = bool(lines or branches)
                attempt.kept = accepted
                state.reason_code = (
                    ReasonCode.ACCEPT_MARGINAL_GAIN if accepted else ReasonCode.REJECT_NO_GAIN
                )
                self.event(
                    state,
                    EventType.GAIN_MEASURED,
                    "coverage_bootstrap",
                    {
                        "new_lines": lines,
                        "new_branches": branches,
                        "new_mutants": [],
                        "mutation_baseline": "Unavailable: initially uncovered; no measured score",
                    },
                )
                if accepted:
                    state.accepted_tests.append(relative)
                self.event(
                    state,
                    EventType.TEST_ACCEPTED if accepted else EventType.TEST_REJECTED,
                    "coverage_bootstrap",
                    attempt.model_dump(),
                    state.reason_code,
                    "accept" if accepted else "reject",
                )
                if not accepted:
                    return state
            # evaluate still enforces stable baseline and both canaries. A canary
            # failure preserves the already-valid coverage test and stops mutation.
            proposal = self.mutation.evaluate(suite, new_tests=(relative,))
            kills = confirmed_kills(
                previous, {r.mutant.mutant_key: r.status for r in proposal.results}
            )
            attempt.new_lines, attempt.new_branches, attempt.new_mutants = (
                lines,
                branches,
                sorted(kills),
            )
            state.counters.mutation_seconds = self.mutation.seconds
            state.mutation_error_seen = self.mutation.error_seen
            if self.mutation.early_reason:
                self.event(
                    state,
                    EventType.MUTATION_EARLY_STOP,
                    "mutation",
                    {"counts": proposal.scores().counts, "final": False},
                    self.mutation.early_reason,
                    "iteration_stop",
                )
            self.event(
                state,
                EventType.GAIN_MEASURED,
                "gain",
                {"new_lines": lines, "new_branches": branches, "new_mutants": sorted(kills)},
            )
            accepted = bool(lines or branches or kills)
            attempt.kept = accepted
            if accepted:
                if relative not in state.accepted_tests:
                    state.accepted_tests.append(relative)
                self.mutation.commit(proposal)
                state.mutation_status = "measured"
                state.mutation_current = proposal
                state.survivors = [
                    r.mutant.mutant_key for r in proposal.results if r.status == "SURVIVED"
                ]
                state.plateau_cycles = (
                    plateau_count(
                        previous_snapshot.scores(), proposal.scores(), state.plateau_cycles
                    )
                    if previous_snapshot is not None
                    else 0
                )
                for target_function in self.functions:
                    measurement = self.measurements[target_function.function_id]
                    added_lines, added_branches = coverage_gain(
                        target_function, measurement, combined
                    )
                    measurement.covered_lines = sorted(
                        set(measurement.covered_lines) | set(added_lines)
                    )
                    measurement.covered_branches = sorted(
                        set(measurement.covered_branches) | set(added_branches)
                    )
                    measurement.missing_lines = sorted(
                        set(measurement.missing_lines) - set(added_lines)
                    )
                    measurement.missing_branches = sorted(
                        set(measurement.missing_branches) - set(added_branches)
                    )
                reason = ReasonCode.ACCEPT_MARGINAL_GAIN
            else:
                reason = ReasonCode.REJECT_NO_GAIN
            state.reason_code = reason
            if not bootstrapping:
                self.event(
                    state,
                    EventType.TEST_ACCEPTED if accepted else EventType.TEST_REJECTED,
                    "gain",
                    attempt.model_dump(),
                    reason,
                    "accept" if accepted else "reject",
                )
            self.stop_for_budget(state)
            return state
        finally:
            if not accepted:
                self.execution.remove_candidate(relative)

    def critic(self, state: FunctionState) -> FunctionState:
        attempt = state.attempts[-1]
        if attempt.failure is not None:
            return super().critic(state)
        assert attempt.writer is not None
        candidates = (
            sorted(
                [r for r in self.mutation.current.results if r.status == "SURVIVED"],
                key=lambda r: (
                    GROUPS.index(r.mutant.group),
                    r.mutant.start_line,
                    r.mutant.mutant_key,
                ),
            )
            if self.mutation.current
            else []
        )
        if not candidates:
            state.phase = "writer"
            state.feedback = (
                "Generate a different test for uncovered boundaries; "
                "do not repeat prior assertions."
            )
            return state
        try:
            diagnosis = diagnose_survivor(
                self.provider,
                self.context,
                candidates[0],
                attempt.writer.test_code,
                self.settings,
                self.model,
                self.provider_name,
                self.sample_index
                + (len(state.attempts) - 1) * (self.settings.llm_json_retries + 1),
                self.recorder(state),
                credentials=self.credentials,
            )
        except BudgetExceeded:
            state.phase = "finish"
            state.reason_code = ReasonCode.SKIP_BUDGET
            return state
        except (ProviderError, InvalidModelOutput):
            state.status = FunctionStatus.ESCALATED
            state.reason_code = ReasonCode.ESCALATE_ENVIRONMENT
            state.phase = "finish"
            return state
        attempt.critic = diagnosis
        state.feedback = diagnosis.model_dump_json() + "\nSURVIVOR\n" + candidates[0].diff
        state.phase = "writer"
        self.event(
            state,
            EventType.CRITIC_DIAGNOSED,
            "critic",
            {"diagnosis": diagnosis.model_dump(), "survivor": candidates[0].model_dump()},
            state.reason_code or ReasonCode.REJECT_NO_GAIN,
            "writer_retry",
        )
        self.stop_for_budget(state)
        return state

    def finish(self, state: FunctionState) -> FunctionState:
        if self.mutation.current is None and not state.accepted_tests:
            # No valid coverage bootstrap: leave mutation unavailable and do not
            # manufacture a baseline or run an expected-to-fail canary.
            return super().finish(state)
        selected = route(state, self.settings) if state.attempts else None
        if selected is not None and selected.reason is not None:
            state.reason_code = selected.reason
        suite = tuple(dict.fromkeys([*self.selected_tests, *state.accepted_tests]))
        final = self.mutation.evaluate(suite, final=True, early=False)
        self.mutation.commit(final)
        state.mutation_current = final
        state.mutation_status = "measured"
        state.mutation_target = self.settings.tau
        state.counters.mutation_seconds = self.mutation.seconds
        state.mutation_error_seen = self.mutation.error_seen
        state.phase = "finish"
        if state.status not in (FunctionStatus.ESCALATED, FunctionStatus.SKIPPED):
            raw = final.scores().raw
            state.status = FunctionStatus.DONE_PARTIAL
            if raw is not None and raw >= self.settings.tau:
                state.status = FunctionStatus.DONE_TARGET_MET
                state.reason_code = ReasonCode.STOP_TARGET_MET
            elif state.reason_code in (
                None,
                ReasonCode.ACCEPT_MARGINAL_GAIN,
                ReasonCode.REJECT_NO_GAIN,
            ):
                state.reason_code = ReasonCode.ESCALATE_RETRY_CAP
        for row in final.results:
            if row.status == "SURVIVED" and (
                any(a.valid for a in state.attempts)
                or suspected_equivalent(row.mutant.original, row.mutant.mutated)
            ):
                row.status = "SUSPECTED_EQUIVALENT"
                row.status_reason += "; not killed before configured stop; equivalence is unproven"
        state.survivors = [
            r.mutant.mutant_key
            for r in final.results
            if r.status in {"SURVIVED", "SUSPECTED_EQUIVALENT"}
        ]
        self.event(
            state,
            EventType.MUTATION_COMPLETED,
            "mutation",
            {
                "snapshot": final.model_dump(),
                "score": final.scores().__dict__,
                "setup_seconds": self.mutation.setup_seconds,
                "execution_seconds": self.mutation.seconds,
                "cache_hits": self.mutation.cache_hits,
                "set_cache_hit": self.mutation.set_cache_hit,
            },
        )
        self.event(
            state,
            EventType.FUNCTION_FINISHED,
            "finish",
            state.model_dump(mode="json"),
            state.reason_code,
            "finish",
        )
        return state
