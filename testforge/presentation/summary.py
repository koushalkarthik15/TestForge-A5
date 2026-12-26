"""An AI-selected summary of canonical, evidence-backed stored statements."""

import hashlib
import json
from pathlib import Path
from typing import TYPE_CHECKING, Any

from pydantic import Field

from testforge.core.base import Contract

if TYPE_CHECKING:
    from testforge.store.queries import RunQueries

SUMMARY_ROOT = Path(__file__).resolve().parents[2] / "artifacts/presentation"


class SummaryPlan(Contract):
    outcome: list[str] = Field(min_length=1, max_length=3)
    changes: list[str] = Field(max_length=4)
    limitations: list[str] = Field(min_length=1, max_length=3)


def evidence_digest(facts: dict[str, Any]) -> str:
    return hashlib.sha256(json.dumps(facts, sort_keys=True).encode()).hexdigest()


def validate_plan(plan: SummaryPlan, facts: dict[str, Any]) -> dict[str, Any]:
    sections = {}
    categories = {"outcome": "outcome", "changes": "change", "limitations": "limit"}
    for section, identities in plan.model_dump().items():
        if len(identities) != len(set(identities)):
            raise ValueError("Duplicate summary fact")
        if any(
            identity not in facts or facts[identity]["category"] != categories[section]
            for identity in identities
        ):
            raise ValueError("Unknown or incorrectly grouped summary fact")
        sections[section] = [{"fact_id": identity, **facts[identity]} for identity in identities]
    if "scope" not in plan.limitations:
        raise ValueError("Summary must include its measured scope")
    return sections


def summary_facts(query: "RunQueries") -> dict[str, Any]:
    """Allowlist measurements and explicit outcomes; exclude raw code and prompts."""
    report = query.report()
    quality = {row["function_id"]: row for row in query.view("quality") or []}
    facts: dict[str, Any] = {
        "scope": {
            "category": "limit",
            "text": (
                "Mutation scores apply to the sampled mutants and selected tests. "
                "Characterisation assertions describe observed behaviour."
            ),
            "evidence": ["report.json"],
        }
    }
    for index, state in enumerate(report["functions"]):
        identity = state["function_id"]
        prefix = f"f{index}"
        function_label = identity.split("::")[-1]
        explanation = query.explain(identity)
        references = [ref for event in explanation["timeline"] for ref in event["evidence"]]
        refs = list(dict.fromkeys(references))
        facts[f"{prefix}.outcome"] = {
            "category": "outcome",
            "text": (
                f"{function_label} reached the target on the selected tests."
                if state["status"] == "DONE_TARGET_MET"
                else (
                    f"{function_label} has a recorded "
                    f"{state['status'].replace('_', ' ').lower()} outcome."
                )
            ),
            "evidence": ["report.json"],
        }
        row = quality.get(identity, {})
        for kind, label in [
            ("line_fraction", "Line coverage"),
            ("branch_fraction", "Branch coverage"),
        ]:
            before, after = row.get("coverage_before") or {}, row.get("coverage_after") or {}
            if before.get(kind) is not None and after.get(kind) is not None:
                facts[f"{prefix}.{kind}"] = {
                    "category": "change",
                    "text": (
                        f"{label} moved from {before[kind]:.1%} to {after[kind]:.1%} "
                        f"for {function_label}."
                    ),
                    "evidence": refs,
                }
        before, after = row.get("baseline") or {}, row.get("current") or {}
        if before.get("raw") is not None and after.get("raw") is not None:
            facts[f"{prefix}.mutation"] = {
                "category": "change",
                "text": (
                    f"Raw mutation strength moved from {before['raw']:.1%} "
                    f"to {after['raw']:.1%} for {function_label}."
                ),
                "evidence": refs,
            }
            uncovered = after.get("counts", {}).get("NOT_COVERED", 0)
            facts[f"{prefix}.uncovered"] = {
                "category": "limit",
                "text": (
                    f"{uncovered} sampled mutants were not covered by selected tests "
                    f"for {function_label}."
                ),
                "evidence": refs,
            }
        else:
            facts[f"{prefix}.missing"] = {
                "category": "limit",
                "text": (
                    f"A compatible mutation before/after measurement is unavailable for {identity}."
                ),
                "evidence": ["report.json"],
            }
        stages = {stage["id"]: stage for stage in explanation["story"]["stages"]}
        repaired = stages["repair"]["measurements"]["accepted_repairs"]
        if repaired is None:
            facts[f"{prefix}.repair"] = {
                "category": "limit",
                "text": f"Repair outcome is unavailable from stored lineage for {function_label}.",
                "evidence": stages["repair"]["evidence"],
            }
        else:
            facts[f"{prefix}.repair"] = {
                "category": "change",
                "text": (
                    f"Accepted repairs linked to recorded failures total {repaired} "
                    f"for {function_label}."
                ),
                "evidence": stages["repair"]["evidence"],
            }
    return facts


def summary_path(run_id: str, facts: dict[str, Any], root: Path = SUMMARY_ROOT) -> Path:
    identity = hashlib.sha256(run_id.encode()).hexdigest()
    return root / identity / (evidence_digest(facts) + ".json")


def read_summary(query: "RunQueries") -> dict[str, Any] | None:
    facts = summary_facts(query)
    path = summary_path(query.report()["run_id"], facts)
    if not path.exists():
        return None
    try:
        if path.is_symlink():
            raise ValueError("Summary symlink is unsupported")
        data = json.loads(path.read_text())
        integrity = data.pop("integrity")
        if (
            data["schema_v"] != 1
            or data["run_id"] != query.report()["run_id"]
            or integrity != evidence_digest(data)
            or data["evidence_digest"] != evidence_digest(facts)
        ):
            raise ValueError("Summary integrity mismatch")
        expected = validate_plan(SummaryPlan.model_validate(data["plan"]), facts)
        if data["sections"] != expected:
            raise ValueError("Summary facts mismatch")
        return {**data, "integrity": integrity}
    except (OSError, ValueError, KeyError, TypeError):
        return {
            "status": "unavailable",
            "reason": "Stored AI summary failed integrity or evidence validation.",
        }
