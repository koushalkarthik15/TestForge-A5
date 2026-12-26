"""Explain/API read the same stored facts and never invent evaluation results."""

from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from testforge.api.app import create_app
from testforge.store.db import RunStore
from testforge.store.queries import RunQueries


def test_stored_views_and_explain_agree(tmp_path: Path) -> None:
    directory = tmp_path / "example"
    directory.mkdir()
    store = RunStore(directory / "run.sqlite")
    store.save(
        "runs", "r", {"run_id": "r", "status": "completed", "selected_function_ids": ["a.py::f"]}
    )
    state = {
        "schema_v": 4,
        "function_id": "a.py::f",
        "source_hash": "a" * 64,
        "status": "DONE_PARTIAL",
    }
    store.save("functions", "r", state, "a.py::f")
    store.close()
    explanation = RunQueries(directory).explain("a.py::f")
    assert explanation["state"]["schema_v"] == 5
    client = TestClient(create_app(tmp_path))
    assert client.get("/runs").json()["data"][0]["run_id"] == "r"
    response = client.get("/runs/r/explain", params={"function_id": "a.py::f"})
    assert response.status_code == 200 and response.json()["data"] == explanation
    assert response.json()["run_directory"] == str(directory.resolve())
    assert client.get("/runs/r/functions").json()["run_directory"] == str(directory.resolve())
    assert client.get("/runs/r/evaluation").json()["available"] is False
    assert client.get("/runs/missing/progress").status_code == 404
    assert client.get("/runs/r/artifacts/not-a-hash").status_code == 404
    with pytest.raises(ValueError):
        RunQueries(directory).artifact("../.env")


def test_run_controller_limits_concurrency_without_executing_a_fake_backend(
    tmp_path: Path, monkeypatch
) -> None:
    """Constructed worker tests controller locking; native TF has separate real tests."""
    import threading

    import testforge.gen.tf_pipeline as pipeline

    started = threading.Event()
    finish = threading.Event()

    def controlled_worker(*args, **kwargs):
        started.set()
        assert finish.wait(10)
        return {"status": "completed", "run_id": "constructed-controller-only"}

    (tmp_path / "sample.py").write_text("def f(x):\n    y=x+1\n    z=y*2\n    return z\n")
    monkeypatch.setattr(pipeline, "generate_tf", controlled_worker)
    client = TestClient(
        create_app(tmp_path / "runs", targets={"demo": tmp_path}, cache=tmp_path / "cache")
    )
    replies = []
    worker = threading.Thread(
        target=lambda: replies.append(
            client.post("/runs", json={"target": "demo", "function_ids": ["sample.py::f"]})
        )
    )
    worker.start()
    try:
        assert started.wait(5)
        assert (
            client.post(
                "/runs", json={"target": "demo", "function_ids": ["sample.py::f"]}
            ).status_code
            == 409
        )
        assert (
            client.post("/runs", json={"target": "../../.env", "function_ids": ["f"]}).status_code
            == 400
        )
    finally:
        finish.set()
        worker.join(10)
    assert not worker.is_alive()
    assert replies[0].status_code == 202


def test_replay_uses_server_experiment_settings(tmp_path: Path, monkeypatch) -> None:
    """A controlled worker checks transport configuration, without target execution."""
    import testforge.gen.tf_pipeline as pipeline
    from testforge.core.config import load_settings

    (tmp_path / "sample.py").write_text("def f(x):\n    y=x+1\n    z=y*2\n    return z\n")
    seen = []

    def worker(target, output, settings, **kwargs):
        seen.append((settings.tau, kwargs["mode"]))
        return {"status": "completed", "run_id": "configuration-only"}

    monkeypatch.setattr(pipeline, "generate_tf", worker)
    client = TestClient(
        create_app(
            tmp_path / "runs",
            targets={"demo": tmp_path},
            cache=tmp_path / "cache",
            settings=load_settings().model_copy(update={"tau": 0.85}),
        )
    )
    targets = client.get("/targets").json()["data"]
    assert targets["demo"][0]["eligible"] is True
    assert (
        client.post("/runs", json={"target": "demo", "function_ids": ["sample.py::f"]}).status_code
        == 202
    )
    assert seen == [(0.85, "replay")]
