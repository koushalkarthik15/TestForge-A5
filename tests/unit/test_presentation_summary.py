"""AI chooses evidence statements; measurements and text remain verified facts."""

import pytest

from testforge.presentation.summary import SummaryPlan, evidence_digest, validate_plan


def facts():
    return {
        "outcome": {
            "text": "Reached the target on the selected tests.",
            "evidence": ["report.json"],
            "category": "outcome",
        },
        "coverage": {
            "text": "Line coverage increased.",
            "evidence": ["artifact:" + "a" * 64],
            "category": "change",
        },
        "scope": {"text": "Selected tests only.", "evidence": ["report.json"], "category": "limit"},
    }


def test_plan_resolves_only_exact_stored_statements():
    plan = SummaryPlan(outcome=["outcome"], changes=["coverage"], limitations=["scope"])
    resolved = validate_plan(plan, facts())
    assert resolved["changes"][0]["text"] == "Line coverage increased."
    assert resolved["limitations"][0]["evidence"] == ["report.json"]


def test_unknown_facts_and_wrong_categories_are_rejected():
    with pytest.raises(ValueError):
        validate_plan(SummaryPlan(outcome=["invented"], changes=[], limitations=["scope"]), facts())
    with pytest.raises(ValueError):
        validate_plan(SummaryPlan(outcome=["coverage"], changes=[], limitations=["scope"]), facts())


def test_digest_changes_with_evidence_and_zero_survives():
    original = facts()
    updated = facts()
    updated["coverage"]["text"] = "0 new lines."
    assert evidence_digest(original) != evidence_digest(updated)
    assert evidence_digest(original) == evidence_digest(dict(reversed(list(original.items()))))


def test_stored_summary_integrity_and_run_identity(tmp_path, monkeypatch):
    import json

    import testforge.presentation.summary as module

    path = tmp_path / "summary.json"
    monkeypatch.setattr(module, "summary_facts", lambda query: facts())
    monkeypatch.setattr(module, "summary_path", lambda run_id, evidence: path)

    class Query:
        def report(self):
            return {"run_id": "r"}

    plan = SummaryPlan(outcome=["outcome"], changes=["coverage"], limitations=["scope"])
    artifact = {
        "schema_v": 1,
        "run_id": "r",
        "evidence_digest": evidence_digest(facts()),
        "plan": plan.model_dump(),
        "sections": validate_plan(plan, facts()),
    }
    artifact["integrity"] = evidence_digest(artifact)
    path.write_text(json.dumps(artifact))
    assert module.read_summary(Query())["run_id"] == "r"
    artifact["run_id"] = "another"
    artifact["integrity"] = evidence_digest(
        {key: value for key, value in artifact.items() if key != "integrity"}
    )
    path.write_text(json.dumps(artifact))
    assert module.read_summary(Query())["status"] == "unavailable"


def test_function_labels_survive_coverage_fact_iteration():
    from testforge.presentation.summary import summary_facts

    class Query:
        def report(self):
            return {
                "functions": [{"function_id": "sample.py::Duration.f", "status": "DONE_TARGET_MET"}]
            }

        def view(self, name):
            return [
                {
                    "function_id": "sample.py::Duration.f",
                    "coverage_before": {"line_fraction": 0.0, "branch_fraction": 0.0},
                    "coverage_after": {"line_fraction": 1.0, "branch_fraction": 1.0},
                    "baseline": {"raw": 0.0},
                    "current": {"raw": 1.0, "counts": {}},
                }
            ]

        def explain(self, identity):
            return {
                "timeline": [],
                "story": {
                    "stages": [
                        {"id": "repair", "measurements": {"accepted_repairs": None}, "evidence": []}
                    ]
                },
            }

    result = summary_facts(Query())
    assert result["f0.line_fraction"]["text"].endswith("for Duration.f.")
    assert result["f0.mutation"]["text"].endswith("for Duration.f.")
    assert result["f0.repair"]["category"] == "limit"
    assert "0.0%" in result["f0.line_fraction"]["text"]
