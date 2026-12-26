"""Stored readiness describes measurements, never inferred execution success."""

import copy
import json
from pathlib import Path

import pytest

from testforge.core.config import load_settings
from testforge.exec.readiness import Readiness


@pytest.fixture
def readiness(tmp_path: Path) -> Readiness:
    target = tmp_path / "target"
    target.mkdir()
    return Readiness(target, tmp_path / "out", load_settings())


def measured() -> dict:
    return {
        "status": "analysis_complete",
        "python_version": "host-version",
        "baseline": {
            "environment_failed": False,
            "mutation_status": "unavailable: baseline analysis does not measure mutation",
            "failing_tests": [],
            "execution": {
                "command": [
                    "python",
                    "-B",
                    "/work/worker.py",
                    "/work/repo",
                    "/work/output-1",
                    '["tests"]',
                    "0",
                ],
                "returncode": 0,
                "timed_out": False,
                "tests": {"tests/test_a.py::test_a": "passed"},
                "coverage": {"files": {}},
                "protected_unchanged": True,
                "collection_errors": [],
                "writes_blocked": [],
            },
        },
        "preflight": {"valid": True},
    }


def test_records_exact_measured_evidence_without_changing_inputs(readiness: Readiness) -> None:
    analysis = measured()
    runtime = {"python": "3.12.9", "packages": {"pytest": "8.4.0"}}
    plan = readiness.data["preparation"]
    before = copy.deepcopy((analysis, runtime, plan))
    readiness.record_analysis(analysis, runtime, plan)
    stored = json.loads(readiness.path.read_text())
    assert stored["baseline"]["status"] == "passed"
    assert stored["pytest_invocation"]["command"] == analysis["baseline"]["execution"]["command"]
    assert stored["pytest_invocation"]["source"] == "baseline.execution.command"
    assert stored["environment"] == runtime
    assert stored["status"] == "checking"
    assert "Project Python version constraints" not in stored["not_assessed"]
    assert "Declared dependency resolution and installation" not in stored["not_assessed"]
    assert "Pre-generation mutation health" in stored["not_assessed"]
    assert stored["assessments"]["mutation"]["status"] == "unavailable"
    assert before == (analysis, runtime, plan)


@pytest.mark.parametrize(
    "change,status",
    [
        ({"returncode": 1, "tests": {"test_a": "failed"}}, "failed"),
        ({"timed_out": True}, "unavailable"),
        ({"collection_errors": ["collection failed"]}, "unavailable"),
        ({"coverage": {}}, "unavailable"),
        ({"tests": {}}, "unavailable"),
    ],
)
def test_baseline_does_not_confuse_failure_with_unmeasured(
    readiness: Readiness, change: dict, status: str
) -> None:
    analysis = measured()
    analysis["baseline"]["execution"].update(change)
    readiness.record_analysis(analysis, {}, readiness.data["preparation"])
    assert readiness.data["baseline"]["status"] == status
    if status == "unavailable":
        assert readiness.data["baseline"]["reason"]


def test_old_reports_and_blocked_resolution_remain_unavailable(readiness: Readiness) -> None:
    readiness.record_analysis({}, {}, {"status": "blocked", "blockers": ["Dynamic metadata"]})
    stored = json.loads(readiness.path.read_text())
    assert stored["baseline"]["status"] == "unavailable"
    assert stored["pytest_invocation"]["command"] is None
    assert len(stored["not_assessed"]) == 3
    assert "Dynamic metadata" in stored["assessments"]["dependencies"]["reason"]


def test_installed_versions_do_not_clear_unresolved_inputs(readiness: Readiness) -> None:
    plan = {**readiness.data["preparation"], "blockers": ["Dynamic metadata"], "status": "blocked"}
    readiness.record_analysis(measured(), {"python": "3.12.9", "packages": {}}, plan)
    assert "Declared dependency resolution and installation" in readiness.data["not_assessed"]


@pytest.mark.parametrize(
    "execution,expected",
    [
        ({"stderr": "ERROR: Missing required plugins: pytest-example>=2"}, "pytest-example>=2"),
        ({"stderr": "ERROR: unrecognized arguments: --example-mode"}, "pytest configuration"),
        ({"failures": [{"missing_module": "example.submodule"}]}, "declared"),
        (
            {"stderr": "ModuleNotFoundError: No module named 'example.submodule'"},
            "example.submodule",
        ),
        ({"stderr": "ConnectionRefusedError: [Errno 111] Connection refused"}, "external services"),
        ({"stderr": "AssertionError: result was false"}, "evidence review"),
    ],
)
def test_actionable_failures_use_only_observed_facts(
    readiness: Readiness, execution: dict, expected: str
) -> None:
    message = readiness.analysis_failure({"baseline": {"execution": execution}})
    assert expected in message
    assert "pip install" not in message


def test_preflight_failure_and_null_legacy_fields(readiness: Readiness) -> None:
    assert "example" in readiness.analysis_failure(
        {
            "baseline": None,
            "preflight": {"collection": {"stderr": "ImportError: Error importing plugin example"}},
        }
    )
    readiness.record_analysis({"baseline": None}, {}, {})
    assert readiness.data["baseline"]["status"] == "unavailable"


def test_assessed_is_not_a_claim_that_requirements_passed(readiness: Readiness) -> None:
    readiness.data["project"]["requires_python"] = ">=3.13"
    plan = {**readiness.data["preparation"], "requirements": ["example==2"]}
    readiness.record_analysis(measured(), {"python": "3.12.9", "packages": {}}, plan)
    assessments = readiness.data["assessments"]
    assert assessments["python"]["problems"][0]["kind"] == "python_constraint"
    assert assessments["dependencies"]["problems"][0]["kind"] == "missing_dependency"
    assert readiness.data["status"] == "checking"


def test_missing_command_is_never_reconstructed(readiness: Readiness) -> None:
    analysis = measured()
    del analysis["baseline"]["execution"]["command"]
    readiness.record_analysis(analysis, {}, {})
    assert readiness.data["baseline"]["status"] == "passed"
    assert readiness.data["pytest_invocation"]["command"] is None


def test_preflight_failure_does_not_erase_successful_baseline(readiness: Readiness) -> None:
    analysis = measured()
    analysis["status"] = "environment_failed"
    analysis["preflight"] = {"valid": False}
    readiness.data["status"] = "blocked"
    readiness.record_analysis(analysis, {}, {})
    assert readiness.data["baseline"]["status"] == "passed"
    assert readiness.data["status"] == "blocked"
