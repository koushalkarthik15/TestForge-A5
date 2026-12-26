"""Stored evidence, including missing historical fields, determines stage outcomes."""

from testforge.store.metrics import RepairEvidence
from testforge.store.story import project_story


def fixture():
    state = {
        "function_id": "sample.py::f",
        "status": "DONE_TARGET_MET",
        "attempts": [
            {
                "attempt_id": "sample.py::f:1",
                "writer": {"test_code": "bad"},
                "valid": False,
                "kept": False,
                "critic": {"diagnosis": "syntax"},
            },
            {
                "attempt_id": "sample.py::f:2",
                "writer": {"test_code": "good"},
                "valid": True,
                "kept": True,
            },
        ],
        "mutation_baseline": None,
        "mutation_current": None,
    }
    analysis = {"ranked": [{"function_id": "sample.py::f", "risk": 0.5}]}
    events = [
        {"event": name, "attempt_id": "sample.py::f:2", "evidence": ["artifact:" + "a" * 64]}
        for name in ["VALIDITY_CHECKED", "FUNCTION_FINISHED"]
    ]
    events.append({"event": "VALIDITY_CHECKED", "attempt_id": "sample.py::f:1", "evidence": []})
    repair = RepairEvidence(
        {"sample.py::f:1"},
        {"sample.py::f:2"},
        {"sample.py::f:1": None, "sample.py::f:2": "sample.py::f:1"},
        set(),
    )
    return state, analysis, events, repair


def test_stages_reflect_recorded_work_and_explicit_repair():
    state, analysis, events, repair = fixture()
    story = project_story(state, analysis, events, selected=True, repair=repair)
    stages = {row["id"]: row for row in story["stages"]}
    assert story["schema_v"] == 1
    for name in ["rank", "select", "generate", "check", "diagnose", "repair", "verdict"]:
        assert stages[name]["status"] == "STAGE_COMPLETE"
    assert stages["mutate"]["status"] == "STAGE_UNAVAILABLE"
    assert stages["check"]["measurements"]["valid_candidates"] == 1
    assert story["feedback"]["sample.py::f:1"] == "FEEDBACK_USED"


def test_historical_missing_lineage_does_not_invent_a_repair():
    state, analysis, events, _ = fixture()
    story = project_story(state, analysis, events, selected=True, repair=None)
    assert story["stages"][5]["status"] == "STAGE_UNAVAILABLE"
    assert story["stages"][5]["measurements"]["accepted_repairs"] is None
    assert story["feedback"]["sample.py::f:1"] == "FEEDBACK_RECORDED"


def test_no_failure_means_diagnosis_and_repair_unexercised():
    state, analysis, events, _ = fixture()
    state["attempts"] = [state["attempts"][1]]
    story = project_story(state, analysis, events, selected=True, repair=None)
    assert story["stages"][4]["status"] == "STAGE_NOT_EXERCISED"
    assert story["stages"][5]["status"] == "STAGE_NOT_EXERCISED"


def test_unselected_function_does_not_acquire_completed_stages():
    story = project_story(None, {"ranked": []}, [], selected=False, repair=None)
    assert all(stage["status"] != "STAGE_COMPLETE" for stage in story["stages"])


def test_active_stage_with_no_response_remains_running():
    state, analysis, events, _ = fixture()
    state.update(status="RUNNING", attempts=[])
    events = [{"event": "ATTEMPT_STARTED", "evidence": []}]
    story = project_story(state, analysis, events, selected=True, repair=None)
    assert story["stages"][2]["status"] == "STAGE_RUNNING"


def test_default_false_validity_without_event_is_unknown():
    state, analysis, _, repair = fixture()
    story = project_story(state, analysis, [], selected=True, repair=repair)
    assert story["stages"][3]["status"] == "STAGE_UNAVAILABLE"


def test_mutation_completion_requires_compatible_exact_scores_and_canaries():
    from testforge.mutation.models import MutationSnapshot
    from testforge.mutation.runner import Mutant, MutantResult

    state, analysis, events, repair = fixture()
    mutant = Mutant.create("sample.py", "test", 0, 1, 1, "return", "return 1", "return 2")
    result = MutantResult(
        mutant=mutant,
        status="KILLED",
        status_reason="fixture",
        wrapper_exit=1,
        duration_s=0,
        backend="cosmic-ray",
        backend_version="8.7.0",
        diff="",
        native_status="",
    )
    snapshot = MutationSnapshot(
        function_id="sample.py::f",
        function_source_hash="a" * 64,
        backend="cosmic-ray",
        backend_version="8.7.0",
        source_hash="b" * 64,
        selected_tests=["test_f"],
        selected_keys=[mutant.mutant_key],
        results=[result],
        final_pass=True,
    )
    state["mutation_baseline"] = snapshot.model_dump(mode="json")
    state["mutation_current"] = snapshot.model_dump(mode="json")
    for name, actual in [("identical", "SURVIVED"), ("first-line-error", "KILLED")]:
        events.append(
            {
                "event": "MUTATION_CANARY_CHECKED",
                "evidence": [],
                "details": [{"name": name, "actual": actual, "expected": actual}],
            }
        )
    assert (
        project_story(state, analysis, events, selected=True, repair=repair)["stages"][6]["status"]
        == "STAGE_COMPLETE"
    )
    state["mutation_current"]["function_source_hash"] = "c" * 64
    assert (
        project_story(state, analysis, events, selected=True, repair=repair)["stages"][6]["status"]
        == "STAGE_UNAVAILABLE"
    )
    state["mutation_current"] = snapshot.model_dump(mode="json")
    state["mutation_current"]["results"][0]["status"] = "NOT_COVERED"
    assert (
        project_story(state, analysis, events, selected=True, repair=repair)["stages"][6]["status"]
        == "STAGE_UNAVAILABLE"
    )


def test_checked_rejected_repair_is_measured_partial():
    state, analysis, events, repair = fixture()
    state["attempts"][1]["kept"] = False
    story = project_story(state, analysis, events, selected=True, repair=repair)
    assert story["stages"][5]["status"] == "STAGE_PARTIAL"
    assert story["stages"][5]["measurements"]["accepted_repairs"] == 0


def test_single_pass_method_has_unexercised_critic_and_repair():
    state, analysis, events, repair = fixture()
    state.update(method="B", attempts=[state["attempts"][0]])
    state["attempts"][0]["critic"] = None
    story = project_story(state, analysis, events, selected=True, repair=repair)
    assert story["stages"][4]["status"] == "STAGE_NOT_EXERCISED"
    assert story["stages"][5]["status"] == "STAGE_NOT_EXERCISED"


def test_preexisting_target_marks_generation_paths_unexercised():
    from testforge.mutation.models import MutationSnapshot
    from testforge.mutation.runner import Mutant, MutantResult

    state, analysis, events, _ = fixture()
    mutant = Mutant.create("sample.py", "test", 0, 1, 1, "return", "return 1", "return 2")
    result = MutantResult(
        mutant=mutant,
        status="KILLED",
        status_reason="fixture",
        wrapper_exit=1,
        duration_s=0,
        backend="cosmic-ray",
        backend_version="8.7.0",
        diff="",
        native_status="",
    )
    snapshot = MutationSnapshot(
        function_id="sample.py::f",
        function_source_hash="a" * 64,
        backend="cosmic-ray",
        backend_version="8.7.0",
        source_hash="b" * 64,
        selected_tests=["test_f"],
        selected_keys=[mutant.mutant_key],
        results=[result],
        final_pass=True,
    ).model_dump(mode="json")
    state.update(
        attempts=[],
        mutation_baseline=snapshot,
        mutation_current=snapshot,
        mutation_target=0.85,
        reason_code="STOP_TARGET_MET",
    )
    for name, actual in [("identical", "SURVIVED"), ("first-line-error", "KILLED")]:
        events.append(
            {
                "event": "MUTATION_CANARY_CHECKED",
                "evidence": [],
                "details": [{"name": name, "actual": actual, "expected": actual}],
            }
        )
    story = project_story(state, analysis, events, selected=True, repair=None)
    assert all(stage["status"] == "STAGE_NOT_EXERCISED" for stage in story["stages"][2:6])
    assert story["stages"][6]["status"] == "STAGE_COMPLETE"
