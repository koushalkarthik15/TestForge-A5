"""Explicit, repeatable derivation; original states/events/artifacts stay immutable."""

import hashlib
import json
from pathlib import Path
from typing import Any

from testforge.core.migrations import read_event
from testforge.core.models import FunctionState
from testforge.core.state_migrations import read_function_state
from testforge.store.coverage import cumulative_coverage
from testforge.store.db import RunStore
from testforge.store.metrics import (
    RepairEvidence,
    derive_metrics,
    measured,
    mutation_health_views,
    ratio,
)
from testforge.store.queries import RunQueries


def repair_evidence(query: RunQueries, states: list[FunctionState]) -> RepairEvidence | None:
    """Older runs lacking explicit repair lineage cannot supply repair rates."""
    candidates = {a.attempt_id for state in states for a in state.attempts if a.writer}
    parents: dict[str, str | None] = {}
    failed: set[str] = set()
    valid: set[str] = set()
    autofix: set[str] = set()
    for row in query.rows("events"):
        event = read_event(row)
        if event.attempt_id is None or event.event not in {
            "ATTEMPT_STARTED",
            "VALIDITY_CHECKED",
            "AUTOFIX_APPLIED",
        }:
            continue
        for reference in event.evidence:
            payload = query.artifact(reference)
            if not isinstance(payload, dict):
                continue
            if event.event == "ATTEMPT_STARTED" and payload.get("repair_lineage_schema_v") == 1:
                parent = payload.get("repair_of_attempt_id")
                if parent is not None and not isinstance(parent, str):
                    return None
                parents[event.attempt_id] = parent
            elif event.event == "VALIDITY_CHECKED":
                if payload.get("valid") is True:
                    valid.add(event.attempt_id)
                elif payload.get("valid") is False:
                    failed.add(event.attempt_id)
            elif event.event == "AUTOFIX_APPLIED" and payload.get("changed") is True:
                autofix.add(event.attempt_id)
    if not candidates.issubset(parents):
        return None
    return RepairEvidence(
        failed=failed & candidates,
        valid=valid & candidates,
        parents=parents,
        autofix_fixed=autofix & failed & valid,
    )


def rebuild_views(directory: Path, *, import_analysis: bool = False) -> dict[str, Any]:
    """Persist versioned derived payloads using the existing SQLite v2 table contract."""
    query = RunQueries(directory)
    report = query.report()
    run_id = report["run_id"]
    states = [read_function_state(row) for row in query.rows("functions")]
    result = derive_metrics(states, repair=repair_evidence(query, states))
    if report.get("method") == "evaluation":
        for key in result.run:
            result.run[key] = measured(None, "comparison_collection; inspect per-method metrics")
    for name in ("llm_calls", "input_tokens", "output_tokens", "mutation_seconds", "wall_seconds"):
        value = report.get("counters", {}).get(name)
        if isinstance(value, int | float):
            result.run[name] = measured(value)
            result.run[name].provenance = "stored_run_counters"
    health = report.get("mutation_health")
    if isinstance(health, dict):
        for metric_name, hit_key, request_key in (
            ("mutation_cache_hit_rate", "set_hits", "set_requests"),
            ("kill_matrix_hit_rate", "matrix_hits", "matrix_requests"),
            ("kill_matrix_use_rate", "matrix_uses", "matrix_requests"),
        ):
            complete = all(
                isinstance(row.get(key), int)
                for row in health.values()
                for key in (hit_key, request_key)
            )
            result.run[metric_name] = (
                ratio(
                    sum(row[hit_key] for row in health.values()),
                    sum(row[request_key] for row in health.values()),
                )
                if complete
                else measured(None, "incomplete_session_telemetry")
            )
    payload: dict[str, Any] = {
        "schema_v": 1,
        "run": {key: value.model_dump(mode="json") for key, value in result.run.items()},
        "functions": {
            identity: {key: value.model_dump(mode="json") for key, value in values.items()}
            for identity, values in result.functions.items()
        },
    }
    health_views, health_total = mutation_health_views(report.get("mutation_health") or {})
    payload["mutation_health"] = health_views
    payload["mutation_health_total"] = health_total
    analysis_view = query.analysis() or {}
    if import_analysis:
        source_path = directory / "analysis" / "report.json"
        if source_path.is_symlink() or not source_path.resolve().is_relative_to(
            directory.resolve()
        ):
            raise ValueError("Unsafe analysis path")
        analysis_view = json.loads(source_path.read_bytes())
    executions: list[dict[str, Any]] = []
    complete_coverage = True
    for state in states:
        for attempt in state.attempts:
            if not attempt.kept:
                continue
            if not attempt.validity_artifact:
                complete_coverage = False
                continue
            validity = query.artifact(attempt.validity_artifact)
            observed = validity.get("executions", []) if isinstance(validity, dict) else []
            if not observed or any(not row.get("coverage", {}).get("files") for row in observed):
                complete_coverage = False
            executions.extend(observed)
    payload["canonical_coverage"] = (
        cumulative_coverage(
            (analysis_view.get("baseline") or {}).get("functions", {}),
            analysis_view.get("functions", []),
            executions,
        )
        if complete_coverage
        else {}
    )
    coverage_names = ("coverage_line_delta", "coverage_branch_delta", "coverage_delta")
    for identity, view in payload["canonical_coverage"].items():
        if identity not in payload["functions"]:
            continue
        baseline = analysis_view["baseline"]["functions"][identity]
        line_total = len(set(baseline["covered_lines"]) | set(baseline["missing_lines"]))
        branch_total = len(
            {tuple(b) for b in [*baseline["covered_branches"], *baseline["missing_branches"]]}
        )
        line_gain = len(view["after"]["covered_lines"]) - len(view["before"]["covered_lines"])
        branch_gain = len(view["after"]["covered_branches"]) - len(
            view["before"]["covered_branches"]
        )
        for name, metric in zip(
            coverage_names,
            (
                ratio(line_gain, line_total),
                ratio(branch_gain, branch_total),
                ratio(line_gain + branch_gain, line_total + branch_total),
            ),
            strict=True,
        ):
            metric.provenance = view["scope"]
            payload["functions"][identity][name] = metric.model_dump(mode="json")
    if states and all(s.function_id in payload["canonical_coverage"] for s in states):
        for name in coverage_names:
            parts = [payload["functions"][s.function_id][name] for s in states]
            metric = ratio(sum(p["numerator"] for p in parts), sum(p["denominator"] for p in parts))
            metric.provenance = "pooled selected-function original baseline and accepted-test union"
            payload["run"][name] = metric.model_dump(mode="json")
    store = RunStore(directory / "run.sqlite")
    try:
        store.save_evidence("metrics_run", run_id, "", "derived-v1", payload)
        for identity, values in payload["functions"].items():
            state = next(s for s in report["functions"] if s["function_id"] == identity)
            mutation = state.get("mutation_current") or {}
            store.save_evidence(
                "metrics_function",
                run_id,
                identity,
                "derived-v1",
                {
                    "schema_v": 1,
                    "metrics": values,
                    "mutation_health": health_views.get(identity),
                    "mutation_backend": mutation.get("backend"),
                    "mutation_backend_version": mutation.get("backend_version"),
                    "operator_policy_hash": mutation.get("operator_policy_hash"),
                },
            )
        if import_analysis:
            source = directory / "analysis" / "report.json"
            if source.is_symlink() or not source.resolve().is_relative_to(directory.resolve()):
                raise ValueError("Unsafe analysis path")
            content = source.read_bytes()
            analysis = json.loads(content)
            store.save_evidence(
                "risk_factors",
                run_id,
                "",
                "analysis-view-v1",
                {
                    "schema_v": 1,
                    "source_sha256": hashlib.sha256(content).hexdigest(),
                    "baseline": analysis.get("baseline"),
                    "functions": analysis.get("functions", []),
                    "ranked": analysis.get("ranked"),
                },
            )
    finally:
        store.close()
    return payload
