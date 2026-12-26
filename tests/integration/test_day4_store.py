"""Derived views are explicitly imported and persisted without rewriting source evidence."""

import json
from pathlib import Path

from testforge.store.db import RunStore
from testforge.store.derived import rebuild_views
from testforge.store.queries import RunQueries


def test_rebuild_is_idempotent_and_dashboard_uses_sqlite(tmp_path: Path) -> None:
    store = RunStore(tmp_path / "run.sqlite")
    store.save("runs", "r", {"run_id": "r", "status": "completed"})
    store.save("functions", "r", {"schema_v": 5, "function_id": "f", "source_hash": "a" * 64}, "f")
    store.close()
    analysis = tmp_path / "analysis"
    analysis.mkdir()
    source = json.dumps({"baseline": {"passed": 3}, "functions": [], "ranked": [{"risk": 0.9}]})
    (analysis / "report.json").write_text(source)
    rebuild_views(tmp_path, import_analysis=True)
    rebuild_views(tmp_path, import_analysis=True)
    assert (analysis / "report.json").read_text() == source
    (analysis / "report.json").unlink()
    query = RunQueries(tmp_path)
    assert query.view("baseline")["baseline"]["passed"] == 3
    assert query.view("risk") == [{"risk": 0.9}]
    assert query.view("metrics")["run"]["valid_test_rate"]["value"] is None
    assert len(query.rows("metrics_run")) == 1


def test_api_rejects_ineligible_targets_before_scheduling_execution(tmp_path: Path) -> None:
    from fastapi.testclient import TestClient

    from testforge.api.app import create_app

    (tmp_path / "sample.py").write_text("def trivial():\n    return 1\n")
    client = TestClient(
        create_app(tmp_path / "runs", targets={"demo": tmp_path}, cache=tmp_path / "cache")
    )
    for identity in ("missing.py::f", "sample.py::trivial"):
        result = client.post("/runs", json={"target": "demo", "function_ids": [identity]})
        assert result.status_code == 422


def test_function_detail_exposes_real_test_changes(tmp_path: Path) -> None:
    store = RunStore(tmp_path / "run.sqlite")
    store.save("runs", "r", {"run_id": "r", "status": "completed"})
    store.save(
        "functions",
        "r",
        {
            "schema_v": 5,
            "function_id": "f",
            "source_hash": "a" * 64,
            "attempts": [
                {
                    "attempt_id": "f:1",
                    "number": 1,
                    "writer": {"test_code": "def test_f():\n    assert 1 == 1\n", "assertions": []},
                },
                {
                    "attempt_id": "f:2",
                    "number": 2,
                    "writer": {"test_code": "def test_f():\n    assert 2 == 2\n", "assertions": []},
                },
            ],
        },
        "f",
    )
    store.close()
    explanation = RunQueries(tmp_path).explain("f")
    changes = explanation["test_diffs"]
    assert len(changes) == 2
    assert "-    assert 1 == 1" in changes[1]["diff"]
    assert "+    assert 2 == 2" in changes[1]["diff"]


def test_unselected_rank_still_has_a_stored_explanation(tmp_path: Path) -> None:
    store = RunStore(tmp_path / "run.sqlite")
    store.save("runs", "r", {"run_id": "r", "status": "completed"})
    store.save_evidence(
        "risk_factors",
        "r",
        "",
        "analysis-view-v1",
        {
            "schema_v": 1,
            "source_sha256": "b" * 64,
            "ranked": [{"function_id": "a.py::f", "risk": 0.75, "ranks": {"complexity": 0.75}}],
            "functions": [],
        },
    )
    store.close()
    value = RunQueries(tmp_path).explain("a.py::f")
    assert value["selected"] is False and value["state"] is None
    assert value["risk"]["risk"] == 0.75


def test_job_poll_exposes_persisted_progress_before_worker_finishes(
    tmp_path: Path, monkeypatch
) -> None:
    """Controlled worker verifies polling only, not real backend execution."""
    import threading

    from fastapi.testclient import TestClient

    import testforge.gen.tf_pipeline as pipeline
    from testforge.api.app import create_app

    (tmp_path / "sample.py").write_text("def f(x):\n    y=x+1\n    z=y*2\n    return z\n")
    ready, finish = threading.Event(), threading.Event()
    root = tmp_path / "runs"

    def worker(target, output, settings, **kwargs):
        output.mkdir()
        store = RunStore(output / "run.sqlite")
        store.save(
            "runs", "controlled-running", {"run_id": "controlled-running", "status": "running"}
        )
        store.close()
        ready.set()
        assert finish.wait(10)
        return {"run_id": "controlled-running", "status": "completed"}

    monkeypatch.setattr(pipeline, "generate_tf", worker)
    client = TestClient(create_app(root, targets={"demo": tmp_path}, cache=tmp_path / "cache"))
    request = threading.Thread(
        target=lambda: client.post(
            "/runs", json={"target": "demo", "function_ids": ["sample.py::f"]}
        )
    )
    request.start()
    try:
        assert ready.wait(5)
        job_id = next(root.iterdir()).name
        result = client.get("/jobs/" + job_id)
        assert result.status_code == 200
        assert result.json()["data"]["run_id"] == "controlled-running"
        assert result.json()["data"]["progress"]["status"] == "running"
    finally:
        finish.set()
        request.join(10)


def test_coverage_metrics_and_quality_include_other_functions_accepted_test_coverage(
    tmp_path: Path,
) -> None:
    from testforge.analysis.baseline import FunctionCoverage
    from testforge.core.models import FunctionState
    from testforge.gen.contracts import WriterResponse
    from testforge.graph.state import AttemptRecord
    from testforge.store.artifacts import put_json

    ref = put_json(
        tmp_path / "artifacts",
        {"executions": [{"coverage": {"files": {"a.py": {"executed_lines": [1, 2, 3, 4]}}}}]},
    )
    baseline = FunctionCoverage(covered_lines=[1], missing_lines=[2])
    other = FunctionCoverage(covered_lines=[3], missing_lines=[4])
    first = FunctionState(
        function_id="a.py::f",
        source_hash="a" * 64,
        baseline=baseline,
        attempts=[
            AttemptRecord(
                attempt_id="a.py::f:1",
                number=1,
                valid=True,
                kept=True,
                validity_artifact=ref,
                writer=WriterResponse(test_code="def test_f():\n    assert True", assertions=[]),
            )
        ],
    )
    second = FunctionState(function_id="a.py::g", source_hash="b" * 64, baseline=other)
    states = [first.model_dump(mode="json"), second.model_dump(mode="json")]
    store = RunStore(tmp_path / "run.sqlite")
    store.save("runs", "r", {"run_id": "r", "status": "completed", "functions": states})
    for state in states:
        store.save("functions", "r", state, state["function_id"])
    store.close()
    analysis = {
        "baseline": {
            "functions": {"a.py::f": baseline.model_dump(), "a.py::g": other.model_dump()}
        },
        "functions": [
            {"function_id": identity, "file_path": "a.py"} for identity in ("a.py::f", "a.py::g")
        ],
    }
    (tmp_path / "analysis").mkdir()
    (tmp_path / "analysis/report.json").write_text(json.dumps(analysis))
    payload = rebuild_views(tmp_path, import_analysis=True)
    assert payload["functions"]["a.py::g"]["coverage_line_delta"]["value"] == 0.5
    assert payload["run"]["coverage_line_delta"]["value"] == 0.5
    quality = RunQueries(tmp_path).view("quality")
    assert quality[1]["coverage_after"]["line_fraction"] == 1
