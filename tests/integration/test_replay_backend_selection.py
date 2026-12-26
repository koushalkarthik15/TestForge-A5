"""Replay backend choices are server-derived and bound to compatible recordings."""

import json

from fastapi.testclient import TestClient

from testforge.api.app import create_app
from testforge.core.config import load_settings
from testforge.mutation.registry import BackendRegistry


def fixture(tmp_path, monkeypatch):
    import testforge.gen.tf_pipeline as pipeline

    target = tmp_path / "target"
    target.mkdir()
    (target / "sample.py").write_text("def f(x):\n    y=x+1\n    z=y*2\n    return z\n")
    cache = tmp_path / "cache"
    cache.mkdir()
    (cache / "saved.json").write_text("{}")
    optional = cache / "inhouse-1.0.0"
    optional.mkdir()
    (optional / "mutation-backend.binding").write_text(
        json.dumps(dict(backend="inhouse", version="1.0.0"))
    )
    (optional / "saved.json").write_text("{}")
    monkeypatch.setattr(BackendRegistry, "enabled", lambda *args: True)
    observed = []

    def controlled_worker(target, output, settings, **kwargs):
        observed.append((settings.mutation_backend, kwargs["provider"].directory))
        return dict(status="completed", run_id="constructed-controller")

    monkeypatch.setattr(pipeline, "generate_tf", controlled_worker)
    client = TestClient(create_app(tmp_path / "runs", targets={"demo": target}, cache=cache))
    return client, observed, cache


def test_metadata_and_explicit_backend_settings(tmp_path, monkeypatch):
    client, observed, cache = fixture(tmp_path, monkeypatch)
    entry = client.get("/targets").json()["data"]["demo"][0]
    assert entry["default_mutation_backend"] == "cosmic-ray"
    options = {row["name"]: row for row in entry["replay_backends"]}
    assert options["cosmic-ray"]["available"]
    assert options["inhouse"]["available"]
    assert not options["mutmut"]["available"]
    assert options["mutmut"]["reason"]
    result = client.post(
        "/runs", json=dict(target="demo", function_ids=["sample.py::f"], mutation_backend="inhouse")
    )
    assert result.status_code == 202
    assert observed == [("inhouse", cache / "inhouse-1.0.0")]
    assert load_settings().mutation_backend == "cosmic-ray"


def test_unavailable_backend_rejected_before_job(tmp_path, monkeypatch):
    client, observed, _ = fixture(tmp_path, monkeypatch)
    result = client.post(
        "/runs", json=dict(target="demo", function_ids=["sample.py::f"], mutation_backend="mutmut")
    )
    assert result.status_code == 409
    assert not observed
    assert "recording" in result.json()["error"]["message"].lower()


def test_omitted_backend_keeps_default_and_unknown_is_invalid(tmp_path, monkeypatch):
    client, observed, cache = fixture(tmp_path, monkeypatch)
    assert (
        client.post("/runs", json=dict(target="demo", function_ids=["sample.py::f"])).status_code
        == 202
    )
    assert observed == [("cosmic-ray", cache)]
    assert (
        client.post(
            "/runs",
            json=dict(target="demo", function_ids=["sample.py::f"], mutation_backend="unknown"),
        ).status_code
        == 422
    )


def test_disabled_certification_rejected_before_job(tmp_path, monkeypatch):
    client, observed, _ = fixture(tmp_path, monkeypatch)
    monkeypatch.setattr(BackendRegistry, "enabled", lambda *args: False)
    response = client.post(
        "/runs", json=dict(target="demo", function_ids=["sample.py::f"], mutation_backend="inhouse")
    )
    assert response.status_code == 409
    assert "certification" in response.json()["error"]["message"]
    assert not observed


def test_wrong_recording_binding_and_live_field_are_rejected(tmp_path, monkeypatch):
    client, observed, cache = fixture(tmp_path, monkeypatch)
    marker = cache / "inhouse-1.0.0/mutation-backend.binding"
    wrong = json.dumps(dict(backend="mutmut", version="3.8.1"))
    marker.write_text(wrong)
    response = client.post(
        "/runs", json=dict(target="demo", function_ids=["sample.py::f"], mutation_backend="inhouse")
    )
    assert response.status_code == 409
    assert not observed
    assert marker.read_text() == wrong
    assert (
        client.post(
            "/runs", json=dict(target="demo", function_ids=["sample.py::f"], mode="live-record")
        ).status_code
        == 422
    )
