"""Versioned HTTP responses preserve evidence and HTTP failure semantics."""

from pathlib import Path

from fastapi.testclient import TestClient

from testforge.api.app import create_app


def test_catalog_and_errors_share_versioned_envelope(tmp_path: Path) -> None:
    client = TestClient(create_app(tmp_path))
    for path, expected in [("/runs", []), ("/targets", {})]:
        response = client.get(path)
        assert response.status_code == 200
        assert response.json() == {
            "schema_v": 1,
            "run_id": None,
            "run_directory": None,
            "available": True,
            "data": expected,
            "error": None,
        }
    for response in [client.get("/jobs/missing"), client.get("/runs/missing/progress")]:
        assert response.status_code == 404
        value = response.json()
        assert value["schema_v"] == 1 and value["available"] is False
        assert value["data"] is None and value["error"]["message"]
    invalid = client.post("/runs", json={})
    assert invalid.status_code == 422
    assert invalid.json()["error"]["code"] == "REQUEST_INVALID"
    assert "input" not in str(invalid.json()["error"].get("details"))


def test_unexpected_errors_are_versioned_and_redacted(tmp_path: Path, monkeypatch) -> None:
    import testforge.api.app as api_module

    def broken_catalog(root: Path):
        raise RuntimeError("private-secret-and-path")

    monkeypatch.setattr(api_module, "catalog", broken_catalog)
    client = TestClient(create_app(tmp_path), raise_server_exceptions=False)
    response = client.get("/runs")
    assert response.status_code == 500
    assert response.json()["schema_v"] == 1
    assert response.json()["error"]["code"] == "INTERNAL_ERROR"
    assert "private-secret" not in response.text
