"""Versioned read projection of observed stages from immutable run evidence."""

from typing import Any

from testforge.mutation.models import MutationSnapshot
from testforge.store.metrics import RepairEvidence


def project_story(
    state: dict[str, Any] | None,
    analysis: dict[str, Any],
    events: list[dict[str, Any]],
    *,
    selected: bool,
    repair: RepairEvidence | None,
) -> dict[str, Any]:
    """Completion describes recorded work, independently of candidate success."""
    current = state or {}
    identity = current.get("function_id")
    ranking = analysis.get("ranked") or []
    rank = next(
        (i + 1 for i, row in enumerate(ranking) if row.get("function_id") == identity), None
    )
    attempts = [row for row in current.get("attempts", []) if row.get("writer")]
    checked = {event.get("attempt_id") for event in events if event["event"] == "VALIDITY_CHECKED"}
    valid = [row for row in attempts if row.get("valid") is True]
    failed = [row for row in attempts if row.get("valid") is False]
    kept = {row["attempt_id"] for row in attempts if row.get("kept") is True}
    diagnoses = [row for row in attempts if row.get("critic")]
    repaired: set[str] = set()
    if repair is not None:
        repaired = RepairEvidence(
            repair.failed, repair.valid & kept, repair.parents, repair.autofix_fixed & kept
        ).fixed()
    active = current.get("status") in {"RUNNING", "QUEUED"}
    stages: list[dict[str, Any]] = []

    def add(
        name: str, complete: bool, applicable: bool, values: dict[str, Any], kinds: set[str]
    ) -> None:
        references = [
            ref for event in events if event["event"] in kinds for ref in event.get("evidence", [])
        ]
        if complete and name == "rank":
            references.append("analysis/report.json")
        if complete and name == "select":
            references.append("report.json")
        status = "STAGE_COMPLETE" if complete else "STAGE_UNAVAILABLE"
        reason = None if complete else "Required stage evidence was not recorded."
        if not selected and name != "rank":
            status, reason = "STAGE_NOT_SELECTED", "Function was not selected for execution."
        elif not applicable:
            status, reason = "STAGE_NOT_EXERCISED", "This execution did not exercise this path."
        elif not complete and active and any(event["event"] in kinds for event in events):
            status, reason = (
                "STAGE_RUNNING",
                "Execution is active and awaiting a completed outcome.",
            )
        stages.append(
            {
                "id": name,
                "status": status,
                "reason": reason,
                "measurements": values,
                "evidence": list(dict.fromkeys(references)),
            }
        )

    add(
        "rank",
        rank is not None,
        True,
        {"rank": rank, "eligible_functions": len(ranking) if "ranked" in analysis else None},
        {"RISK_COMPUTED"},
    )
    add(
        "select",
        selected and state is not None,
        selected,
        {"selected": selected},
        {"TARGETS_SELECTED", "RUN_STARTED"},
    )
    add(
        "generate",
        bool(attempts),
        selected,
        {"candidates": len(attempts)},
        {"ATTEMPT_STARTED", "LLM_CALL"},
    )
    add(
        "check",
        bool(attempts) and all(row["attempt_id"] in checked for row in attempts),
        selected,
        {"valid_candidates": len(valid), "rejected_candidates": len(failed)},
        {"VALIDITY_CHECKED", "SAFETY_CHECKED"},
    )
    add(
        "diagnose",
        bool(diagnoses),
        bool(failed) or bool(diagnoses),
        {"responses": len(diagnoses)},
        {"CRITIC_DIAGNOSED"},
    )
    add(
        "repair",
        bool(repaired),
        bool(failed),
        {"accepted_repairs": len(repaired) if repair is not None else None},
        {"ATTEMPT_STARTED", "TEST_ACCEPTED"},
    )
    if repair is not None and not repaired:
        completed_retries = [
            child
            for child, parent in repair.parents.items()
            if parent in repair.failed and child in checked
        ]
        if completed_retries:
            stages[-1]["status"] = "STAGE_PARTIAL"
            stages[-1]["reason"] = "Checked repair retries produced no accepted repaired candidate."
            stages[-1]["measurements"]["checked_retries"] = len(completed_retries)
    if current.get("method") == "B":
        for stage in stages:
            if stage["id"] in {"diagnose", "repair"}:
                stage["status"] = "STAGE_NOT_EXERCISED"
                stage["reason"] = "Method B uses a single Writer pass."
    baseline = current.get("mutation_baseline")
    final = current.get("mutation_current")
    measured = False
    mutation: dict[str, Any] = {"baseline": None, "final": None}
    if baseline is not None and final is not None:
        before, after = (
            MutationSnapshot.model_validate(baseline),
            MutationSnapshot.model_validate(final),
        )
        old, new = before.scores(), after.scores()
        compatible = (
            before.function_id,
            before.function_source_hash,
            before.backend,
            before.backend_version,
            before.operator_policy_hash,
        ) == (
            after.function_id,
            after.function_source_hash,
            after.backend,
            after.backend_version,
            after.operator_policy_hash,
        ) and set(before.selected_keys) == set(after.selected_keys)
        canaries = {
            detail.get("name"): detail
            for event in events
            if event["event"] == "MUTATION_CANARY_CHECKED"
            for detail in event.get("details", [])
            if isinstance(detail, dict)
        }
        canaries_ok = all(
            name in canaries and canaries[name].get("actual") == canaries[name].get("expected")
            for name in ("identical", "first-line-error")
        )
        measured = (
            compatible
            and canaries_ok
            and after.final_pass
            and old.raw is not None
            and new.raw is not None
        )
        mutation = {
            "baseline": old.raw,
            "final": new.raw,
            "baseline_counts": old.counts,
            "final_counts": new.counts,
            "compatible": compatible,
            "canaries_passed": canaries_ok,
        }
    add("mutate", measured, selected, mutation, {"MUTATION_CANARY_CHECKED", "MUTATION_COMPLETED"})
    target = current.get("mutation_target")
    if (
        measured
        and not attempts
        and isinstance(target, int | float)
        and mutation["baseline"] >= target
        and current.get("status") == "DONE_TARGET_MET"
        and current.get("reason_code") == "STOP_TARGET_MET"
    ):
        for stage in stages[2:6]:
            stage["status"] = "STAGE_NOT_EXERCISED"
            stage["reason"] = "Existing tests already met the stored mutation target."
    terminal = current.get("status") in {"DONE_TARGET_MET", "DONE_PARTIAL", "ESCALATED", "SKIPPED"}
    add(
        "verdict",
        terminal and any(event["event"] == "FUNCTION_FINISHED" for event in events),
        selected,
        {"status": current.get("status"), "reason_code": current.get("reason_code")},
        {"FUNCTION_FINISHED"},
    )
    return {
        "schema_v": 1,
        "provenance": "stored_events_artifacts_and_state",
        "stages": stages,
        "feedback": {
            row["attempt_id"]: "FEEDBACK_USED"
            if row["attempt_id"] in repaired
            else "FEEDBACK_RECORDED"
            for row in diagnoses
        },
    }
