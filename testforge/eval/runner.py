"""Serial isolated method evaluation with explicit compatible measurement records."""

import hashlib
import json
import subprocess
import time
from dataclasses import asdict
from pathlib import Path
from typing import Any, Literal, cast
from uuid import uuid4

from testforge.analysis.pipeline import analyze
from testforge.analysis.scanner import scan_repository
from testforge.core.config import Settings
from testforge.core.resources import resource_path
from testforge.eval.accounting import case_provenance, collection_counters
from testforge.eval.comparisons import group_comparisons
from testforge.eval.evidence import export_measurements, record_measurement
from testforge.eval.protocol import EvaluationProtocol
from testforge.eval.recovery import recover_generation, retained_provenances, validate_resume
from testforge.exec.isolated import IsolatedExecutor, IsolatedSession
from testforge.exec.sandbox import snapshot
from testforge.gen.llm.provider import LLMProvider
from testforge.gen.pipeline import generate
from testforge.gen.policy_identity import generation_policy_hash
from testforge.gen.tf_pipeline import generate_tf
from testforge.mutation.backends import backend_version
from testforge.mutation.container import WarmContainer, image_for_backend
from testforge.mutation.orchestrator import MutationOrchestrator
from testforge.mutation.registry import BackendRegistry
from testforge.mutation.selection import select_tests
from testforge.store.db import RunStore


def run_evaluation(
    target: Path,
    output: Path,
    settings: Settings,
    protocol: EvaluationProtocol,
    provider: LLMProvider,
    *,
    credentials: tuple[str, ...] = (),
    resume: bool = False,
) -> dict[str, Any]:
    """No method gets measurement-only survivor feedback during B/C generation."""
    from testforge.gen.llm.replay import bind_mutation_backend

    started = time.perf_counter()
    target, output = target.resolve(), output.resolve()
    if output.is_relative_to(target):
        raise ValueError("Evaluation output must be outside the target")
    provider_directory = getattr(provider, "directory", None)
    if isinstance(provider_directory, Path) and provider_directory.resolve().is_relative_to(target):
        raise ValueError("Provider recordings/cache must be outside the target")
    if any(method != "A" for method in protocol.methods):
        bind_mutation_backend(provider, settings.mutation_backend)
    protected = snapshot(target)
    revision = subprocess.check_output(
        ["git", "-C", str(target), "rev-parse", "HEAD"], text=True, timeout=15
    ).strip()
    image = subprocess.check_output(
        [
            "docker",
            "image",
            "inspect",
            "--format",
            "{{.Id}}",
            image_for_backend(settings.mutation_backend),
        ],
        text=True,
        timeout=30,
    ).strip()
    BackendRegistry(
        resource_path(f"docs/verification/{settings.mutation_backend}-enablement.json")
    ).require(settings.mutation_backend, backend_version(settings.mutation_backend), image)
    output.mkdir(parents=True, exist_ok=resume)
    effective = settings.model_copy(update={"max_total_tokens": protocol.max_total_tokens})
    manifest = {
        "schema_v": 1,
        "generation_policy_hash": generation_policy_hash(),
        "protocol": protocol.model_dump(mode="json"),
        "target_revision": revision,
        "target_files_hash": hashlib.sha256(
            json.dumps(protected, sort_keys=True).encode()
        ).hexdigest(),
        "image_id": image,
        "effective_config": effective.model_dump(mode="json"),
    }
    prior: dict[str, Any] | None = None
    if resume:
        if "A" not in protocol.methods:
            raise ValueError("Resume currently requires recorded A references")
        old_manifest = json.loads((output / "manifest.json").read_text())
        validate_resume(old_manifest, manifest, [])
        prior = json.loads((output / "report.json").read_text())
        analysis = json.loads((output / "analysis/report.json").read_text())
    else:
        (output / "manifest.json").write_text(json.dumps(manifest, indent=2) + "\n")
        analysis = analyze(
            target,
            output / "analysis",
            effective,
            trusted_dev=True,
            executor=IsolatedExecutor(output / "analysis-executions"),
        )
    if analysis["status"] != "analysis_complete" or analysis["baseline"]["failing_tests"]:
        raise ValueError("Evaluation baseline/preflight failed before provider calls")
    indexed = {
        f.function_id: f
        for f in scan_repository(target, effective, analysis["testability_patterns"])
    }
    eligible = {r["function_id"] for r in analysis["ranked"]}
    if set(protocol.function_ids) - eligible:
        raise ValueError("Evaluation cohort contains ineligible functions")
    baseline_ids = list(analysis["baseline"]["execution"]["tests"])
    rows: list[dict[str, Any]] = []
    generations: list[dict[str, Any]] = []
    generation_cases: dict[tuple[str, int], dict[str, Any]] = {}
    run_id = prior["run_id"] if prior else str(uuid4())
    resumed_wall = 0.0
    if prior:
        store = RunStore(output / "run.sqlite")
        try:
            rows.extend(export_measurements(store, output, run_id))
        finally:
            store.close()
        if rows != prior["measurements"]:
            raise ValueError("Retained report and event export differ")
        validate_resume(manifest, manifest, rows)
        resumed_wall = prior["wall_seconds"]
        accounted = set(prior.get("registered_generation_runs", [])) | {
            row["generation_run"] for row in rows if row.get("generation_run")
        }
        recovered = []
        for repeat in range(protocol.repeats):
            for method in protocol.methods:
                if method == "A":
                    continue
                directory = output / f"repeat-{repeat}" / method / "generation"
                generation = recover_generation(directory, manifest, method, repeat, effective)
                if generation:
                    generation["recovered_provenances"] = retained_provenances(
                        directory, getattr(provider, "directory", None)
                    )
                    generations.append(generation)
                    generation_cases[method, repeat] = generation
                    recovered.append(
                        {
                            "path": str(directory.relative_to(output)),
                            "run_id": generation["run_id"],
                            "report_sha256": hashlib.sha256(
                                (directory / "report.json").read_bytes()
                            ).hexdigest(),
                        }
                    )
                    if generation["run_id"] not in accounted:
                        resumed_wall += generation.get(
                            "wall_seconds", generation["counters"]["wall_seconds"]
                        )
        backup = output / "report-before-resume.json"
        suffix = 1
        while backup.exists():
            suffix += 1
            backup = output / f"report-before-resume-{suffix}.json"
        backup.write_bytes((output / "report.json").read_bytes())
        continuation = output / (
            "continuation.json" if suffix == 1 else f"continuation-{suffix}.json"
        )
        continuation.write_text(
            json.dumps(
                {
                    "run_id": run_id,
                    "retained_cases": len(rows),
                    "generations": recovered,
                    "timing_note": ("recorded elapsed; abandoned work unavailable; pause excluded"),
                },
                indent=2,
            )
            + "\n"
        )

    def measure(
        method: str, repeat: int, generation: dict[str, Any] | None, directory: Path
    ) -> list[dict[str, Any]]:
        accepted = [
            relative
            for state in (generation or {}).get("functions", [])
            for relative in state["accepted_tests"]
        ]
        results = []
        for identity in protocol.function_ids:
            existing = next(
                (
                    row
                    for row in rows
                    if row["method"] == method
                    and row["repeat_index"] == repeat
                    and row["function_ids"] == [identity]
                ),
                None,
            )
            if existing:
                results.append(existing)
                continue
            function = indexed[identity]
            measured = analysis["baseline"]["functions"][identity]
            evidence = directory / hashlib.sha256(identity.encode()).hexdigest()[:12]
            suffix = 0
            original_evidence = evidence
            while evidence.exists():
                suffix += 1
                evidence = original_evidence.with_name(
                    original_evidence.name + f"-continuation-{suffix}"
                )
            with WarmContainer(target, effective, evidence) as container:
                execution = IsolatedSession(container)
                for relative in accepted:
                    execution.add_test(
                        relative, (directory.parent / "generation" / relative).read_text()
                    )
                session = MutationOrchestrator(effective).start_session(
                    execution, function, output / "measurement-cache"
                )
                try:
                    selected = select_tests(
                        baseline_ids,
                        measured["tests"],
                        accepted,
                        sorted({node.split("::")[0] for node in measured["tests"]}),
                    )
                    record: dict[str, Any] = {
                        "generation_policy_hash": manifest["generation_policy_hash"],
                        "method": method,
                        "function_ids": [identity],
                        "repeat_index": repeat,
                        "target_revision": revision,
                        "target_files_hash": manifest["target_files_hash"],
                        "backend": settings.mutation_backend,
                        "backend_version": backend_version(settings.mutation_backend),
                        "operator_policy_hash": hashlib.sha256(
                            Path(__file__).parents[1].joinpath("mutation/operators.py").read_bytes()
                        ).hexdigest(),
                        "image_id": image,
                        "mutant_keys": [m.mutant_key for m in session.mutants],
                        "selection_policy": "covering-generated-module-full-v1",
                        "provider": protocol.provider,
                        "model": protocol.model,
                        "cache_policy": "shared-compatible-cache-with-fresh-canaries",
                        "parameters": {
                            "temperature": effective.llm_temperature,
                            "seed": effective.llm_seed,
                            "max_output_tokens": effective.llm_max_output_tokens,
                            "context_token_cap": effective.context_token_cap,
                            "max_attempts": effective.max_attempts,
                            "config_hash": effective.config_hash,
                        },
                        "budgets": {
                            "max_total_tokens": protocol.max_total_tokens,
                            "max_llm_calls": effective.max_llm_calls,
                            "max_mutation_seconds": effective.max_mutation_seconds,
                        },
                        "execution_mode": "isolated",
                        "constructed": protocol.constructed,
                        "selected_tests": list(selected),
                        "mutation_score": None,
                        "score_note": "Unavailable: measurement not completed",
                        "generation_counters": (generation or {}).get("counters"),
                        "generation_run": (generation or {}).get("run_id"),
                    }
                    try:
                        result = session.evaluate(selected, final=True, early=False)
                        session.commit(result)
                        record.update(
                            mutation_score=result.scores().raw,
                            score=asdict(result.scores()),
                            score_note=None,
                            mutation_seconds=session.seconds,
                        )
                        native_snapshot = evidence / "final-snapshot.json"
                        native_snapshot.write_text(result.model_dump_json(indent=2))
                        record["native_snapshot"] = native_snapshot.relative_to(output).as_posix()
                        record["native_snapshot_sha256"] = hashlib.sha256(
                            native_snapshot.read_bytes()
                        ).hexdigest()
                    except RuntimeError as error:
                        record["score_note"] = "Unavailable: " + str(error)
                    record["recording_provenance"] = case_provenance(
                        generation,
                        (generation or {}).get(
                            "recovered_provenances", getattr(provider, "provenances", set())
                        ),
                    )
                    record["constructed"] = protocol.constructed or any(
                        value not in {"real-provider", "no-model-calls"}
                        for value in record["recording_provenance"]
                    )
                    record["mutation_seconds"] = session.seconds
                    record["set_cache_hit"] = session.set_cache_hit
                    record["kill_matrix_hits"] = session.cache_hits
                    results.append(record)
                finally:
                    session.close()
        return results

    recorded_count = len(rows)

    def save(status: str = "running") -> dict[str, Any]:
        nonlocal recorded_count
        evidence_store = RunStore(output / "run.sqlite")
        try:
            for row in rows[recorded_count:]:
                record_measurement(evidence_store, output, run_id, effective, row)
            recorded_count = len(rows)
            exported = export_measurements(evidence_store, output, run_id)
        finally:
            evidence_store.close()
        if exported != rows:
            raise ValueError("Evaluation event export differs from observed measurements")
        report: dict[str, Any] = {
            "run_id": run_id,
            "status": status,
            "method": "evaluation",
            "evaluation_schema_v": 1,
            "mode": protocol.mode,
            "execution_mode": "docker isolated",
            "mutation_backend": settings.mutation_backend,
            "mutation_backend_version": backend_version(settings.mutation_backend),
            "image_id": image,
            "evaluation": group_comparisons(exported),
            "measurements": exported,
            "measurement_lineage": "evaluation MUTATION_COMPLETED event artifacts",
            "wall_seconds": resumed_wall + time.perf_counter() - started,
            "constructed": protocol.constructed,
            "original_unchanged": snapshot(target) == protected,
            "network_calls": sum(g.get("network_calls", 0) for g in generations),
            "timing_scope": (
                "wall includes preflight; mutation includes generation and final measurements"
            ),
            "counters": collection_counters(
                generations, rows, resumed_wall + time.perf_counter() - started
            ),
            "registered_generation_runs": [g["run_id"] for g in generations],
            "timing_complete": not resume,
            "continuation_timing_note": (
                "accumulated recorded elapsed; abandoned work unavailable; pause excluded"
                if resume
                else None
            ),
        }
        store = RunStore(output / "run.sqlite")
        try:
            store.save("runs", run_id, report)
            for row in rows:
                key = f"{row['method']}:{row['repeat_index']}:{row['function_ids'][0]}"
                store.save_evidence("metrics_run", run_id, "", key, row)
        finally:
            store.close()
        (output / "report.json").write_text(json.dumps(report, indent=2) + "\n")
        from testforge.store.derived import rebuild_views

        rebuild_views(output, import_analysis=True)
        return report

    for repeat in range(protocol.repeats):
        reference_dir = output / f"repeat-{repeat}" / "A" / "measurement"
        reference_dir.mkdir(parents=True, exist_ok=resume)
        reference = measure("A", repeat, None, reference_dir)
        before = {r["function_ids"][0]: r for r in reference}
        if "A" in protocol.methods:
            rows.extend(row for row in reference if row not in rows)
        save()
        for method in protocol.methods:
            if method == "A":
                continue
            directory = output / f"repeat-{repeat}" / method
            directory.mkdir(parents=True, exist_ok=True)
            ordering = (
                analysis["ranked"]
                if method != "TF-R"
                else sorted(
                    analysis["ranked"], key=lambda r: (-r["coverage_gap"], r["function_id"])
                )
            )
            identities = [
                r["function_id"] for r in ordering if r["function_id"] in protocol.function_ids
            ]
            common: dict[str, Any] = dict(
                provider=provider,
                model=protocol.model,
                provider_name=protocol.provider,
                function_ids=identities,
                mode=protocol.mode,
                sample_index=repeat * effective.max_attempts * (effective.llm_json_retries + 1),
                credentials=credentials,
            )
            generation = generation_cases.get((method, repeat))
            if generation is not None:
                pass  # Validated completed generation; never make its provider calls again.
            elif method in {"B", "C"}:
                generation = generate(
                    target,
                    directory / "generation",
                    effective,
                    method=method,
                    trusted_dev=False,
                    isolated=True,
                    **common,
                )
            else:
                generation = generate_tf(
                    target,
                    directory / "generation",
                    effective,
                    method=cast(Literal["TF", "TF-R"], method),
                    cache_directory=output / "measurement-cache",
                    **common,
                )
            generation_cases[method, repeat] = generation
            if not any(g["run_id"] == generation["run_id"] for g in generations):
                generations.append(generation)
            measured_rows = measure(method, repeat, generation, directory / "measurement")
            for row in measured_rows:
                baseline = before[row["function_ids"][0]]
                compatible = set(baseline["mutant_keys"]) == set(row["mutant_keys"])
                old, new = baseline["mutation_score"], row["mutation_score"]
                row["mutation_baseline"] = old
                row["mutation_baseline_note"] = baseline["score_note"]
                row["mutation_score_delta"] = (
                    new - old if compatible and old is not None and new is not None else None
                )
                row["processing_order"] = identities
            rows.extend(row for row in measured_rows if row not in rows)
            if snapshot(target) != protected:
                raise RuntimeError("INVALID: original target changed during evaluation")
            save()
        save()
    if snapshot(target) != protected:
        raise RuntimeError("INVALID: original target changed during evaluation")
    if generation_policy_hash() != manifest["generation_policy_hash"]:
        raise RuntimeError(
            "Generation policy changed during evaluation; retain partial results separately"
        )
    return save("completed")
