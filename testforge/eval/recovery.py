"""Fail-closed evaluation continuation with preserved native and generation evidence."""

import json
from pathlib import Path
from typing import Any

from testforge.core.config import Settings
from testforge.gen.llm.provider import LLMRequest, digest
from testforge.store.queries import RunQueries


def validate_resume(
    old: dict[str, Any], current: dict[str, Any], rows: list[dict[str, Any]]
) -> set[tuple[str, int, str]]:
    if old != current:
        raise ValueError("Evaluation resume manifest mismatch")
    protocol = current["protocol"]
    planned = {
        (method, repeat, identity)
        for method in protocol["methods"]
        for repeat in range(protocol["repeats"])
        for identity in protocol["function_ids"]
    }
    seen: set[tuple[str, int, str]] = set()
    for row in rows:
        if len(row["function_ids"]) != 1:
            raise ValueError("Expected one function per measurement")
        key = row["method"], row["repeat_index"], row["function_ids"][0]
        if key in seen:
            raise ValueError("Duplicate completed evaluation case")
        if key not in planned:
            raise ValueError("Evaluation row outside planned cases")
        seen.add(key)
    return seen


def recover_generation(
    directory: Path, manifest: dict[str, Any], method: str, repeat: int, settings: Settings
) -> dict[str, Any] | None:
    if not directory.exists():
        return None
    path = directory / "report.json"
    if not path.is_file() or path.is_symlink():
        raise ValueError(
            "Partial generation requires explicit recovery; never regenerate implicitly"
        )
    report: dict[str, Any] = json.loads(path.read_text())
    protocol = manifest["protocol"]
    expected = {
        "status": "completed",
        "method": method,
        "generation_policy_hash": manifest["generation_policy_hash"],
        "effective_config": manifest["effective_config"],
        "model": protocol["model"],
        "provider": protocol["provider"],
        "mode": protocol["mode"],
    }
    base = repeat * settings.max_attempts * (settings.llm_json_retries + 1)
    if method in {"B", "C"}:
        expected["sample_index"] = base
    if any(report.get(key) != value for key, value in expected.items()):
        raise ValueError("Retained generation identity mismatch")
    if set(report["selected_function_ids"]) != set(protocol["function_ids"]):
        raise ValueError("Retained generation cohort mismatch")
    analysis = json.loads((directory / "analysis/report.json").read_text())
    import hashlib

    source_hash = hashlib.sha256(
        json.dumps(analysis["target_file_hashes"], sort_keys=True).encode()
    ).hexdigest()
    if source_hash != manifest["target_files_hash"]:
        raise ValueError("Retained generation source mismatch")
    query = RunQueries(directory)
    if query.report()["run_id"] != report["run_id"]:
        raise ValueError("Retained generation store mismatch")
    for call in query.rows("llm_calls"):
        sample = call["request"]["sample_index"]
        if not base <= sample < base + settings.max_attempts * (settings.llm_json_retries + 1):
            raise ValueError("Retained generation sample mismatch")
    for state in report["functions"]:
        accepted = [attempt for attempt in state["attempts"] if attempt["kept"]]
        for relative, attempt in zip(state["accepted_tests"], accepted, strict=True):
            path = directory / relative
            if path.is_symlink() or not path.resolve().is_relative_to(directory.resolve()):
                raise ValueError("Unsafe retained generated test path")
            if path.read_text() != attempt["writer"]["test_code"]:
                raise ValueError("Retained generated test changed")
            validity = query.artifact(attempt["validity_artifact"])
            if not validity["valid"] or len(validity["executions"]) != settings.validity_reruns:
                raise ValueError("Retained acceptance lacks validity evidence")
    return report


def retained_provenances(directory: Path, cache: Path | None) -> set[str]:
    """Verify cached provenance without invoking a provider or counting a new call."""
    calls = RunQueries(directory).rows("llm_calls")
    if not calls:
        return set()
    if cache is None:
        return {"unknown"}
    result = set()
    for call in calls:
        request = LLMRequest.model_validate(call["request"])
        record = json.loads((cache / f"{request.cache_key}.json").read_text())
        checksum = record.pop("integrity", None)
        if checksum != digest(record) or record["request"] != request.model_dump():
            raise ValueError("Retained recording integrity mismatch")
        result.add(record.get("provenance") or "unknown")
    return result
