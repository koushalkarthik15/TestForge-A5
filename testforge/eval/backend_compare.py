"""Backend measurement command; only certified enabled tools run, with no ranking."""

import subprocess
from pathlib import Path
from typing import Any

from testforge.analysis.scanner import FunctionRef
from testforge.core.config import Settings
from testforge.core.resources import resource_path
from testforge.mutation.backends import backend_version
from testforge.mutation.container import image_for_backend
from testforge.mutation.orchestrator import MutationOrchestrator
from testforge.mutation.registry import BackendRegistry
from testforge.mutation.runner import BACKEND_VERSIONS


def compare_checkpoint(
    target: Path,
    output: Path,
    function: FunctionRef,
    settings: Settings,
    tests: list[str],
) -> dict[str, Any]:
    """Measure each enabled backend separately, preserving its own mutant scope."""
    receipt_root = resource_path("docs/verification")
    enabled = []
    for name in BACKEND_VERSIONS:
        receipt = receipt_root / f"{name}-enablement.json"
        if name != settings.mutation_backend and not receipt.exists():
            continue
        try:
            image = subprocess.check_output(
                ["docker", "image", "inspect", "--format", "{{.Id}}", image_for_backend(name)],
                text=True,
                timeout=30,
                stderr=subprocess.PIPE,
            ).strip()
        except subprocess.CalledProcessError:
            if name == settings.mutation_backend:
                raise
            continue
        registry = BackendRegistry(receipt)
        if name == settings.mutation_backend:
            registry.require(name, backend_version(name), image)
        if registry.enabled(name, backend_version(name), image):
            enabled.append(name)
    records = []
    for name in enabled:
        result = MutationOrchestrator(settings.model_copy(update={"mutation_backend": name})).run(
            target,
            function.file_path,
            function.start_line,
            function.end_line,
            output / name if len(enabled) > 1 else output,
            covering=tests,
            function_id=function.function_id,
        )
        records.append(_summary(result))
    return {
        "function_id": function.function_id,
        "enabled_backends": len(records),
        "notice": (
            "Counts belong to each backend's own mutants. "
            "No cross-backend score comparison or ranking."
        ),
        "backends": records,
    }


def _summary(result: dict[str, object]) -> dict[str, Any]:
    score = result.get("score")
    counts = score.get("counts") if isinstance(score, dict) else None
    if isinstance(counts, dict):
        counts = {
            name: counts.get(name, 0)
            for name in (
                "KILLED",
                "SURVIVED",
                "SUSPECTED_EQUIVALENT",
                "TIMEOUT",
                "ERROR",
                "UNRUN",
                "NOT_COVERED",
            )
        }
    summary = {
        key: result.get(key)
        for key in (
            "backend",
            "backend_version",
            "status",
            "selected_mutants",
            "selected_test_count",
            "full_test_count",
            "setup_seconds",
            "execution_seconds",
            "wall_seconds",
            "seconds_per_mutant",
            "canaries",
            "operator_policy_hash",
        )
    }
    summary["counts"] = counts
    summary["mutants_run"] = (
        sum(value for name, value in counts.items() if name not in {"UNRUN", "NOT_COVERED"})
        if isinstance(counts, dict)
        else None
    )
    return summary
