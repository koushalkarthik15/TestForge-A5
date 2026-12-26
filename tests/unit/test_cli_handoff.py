"""Deterministic handoff checks use labelled HTTP fixtures, never execute targets."""

import json
import subprocess
import sys
from pathlib import Path

import pytest

from testforge.cli.handoff import Viewer, completion_lines
from testforge.exec.guard import execution_guard


def test_origins_default_and_reject_remote_or_credentials() -> None:
    assert Viewer.from_environment({}).dashboard == "http://127.0.0.1:3000"
    assert Viewer.from_environment({}).api == "http://127.0.0.1:8000"
    for bad in [
        "https://example.com",
        "http://user@localhost",
        "http://localhost/x",
        "http://localhost?x=1",
        "http://localhost:99999",
        "file:///tmp/a",
    ]:
        with pytest.raises(ValueError, match="loopback"):
            Viewer.from_environment({"TESTFORGE_API_URL": bad})


def test_handoff_encodes_function_and_checks_both_api_paths(tmp_path: Path) -> None:
    report = {"run_id": "actual-id", "functions": [{"function_id": "dir/a b.py::f"}]}
    calls = []

    def read(url: str) -> bytes:
        calls.append(url)
        if url.endswith("/metrics"):
            return json.dumps(
                {
                    "schema_v": 1,
                    "available": True,
                    "run_id": "actual-id",
                    "run_directory": str(tmp_path.resolve()),
                    "data": {},
                }
            ).encode()
        return b"<!doctype html><html></html>"

    lines = completion_lines(report, tmp_path, Viewer.from_environment({}), read=read)
    assert "View results: http://127.0.0.1:3000/runs/actual-id" in lines
    assert any("dir%2Fa%20b.py%3A%3Af" in line for line in lines)
    assert any(":3000/api/runs/actual-id/metrics" in url for url in calls)
    assert any(":8000/runs/actual-id/metrics" in url for url in calls)


@pytest.mark.parametrize("problem", ["offline", "directory", "id", "schema", "html"])
def test_unreachable_or_mismatched_viewer_never_claims_ready(tmp_path: Path, problem: str) -> None:
    def read(url: str) -> bytes:
        if problem == "offline":
            raise OSError("connection refused")
        if not url.endswith("/metrics"):
            return b"unrelated service" if problem == "html" else b"<html></html>"
        return json.dumps(
            {
                "schema_v": 2 if problem == "schema" else 1,
                "available": True,
                "run_id": "other" if problem == "id" else "r",
                "run_directory": "/wrong" if problem == "directory" else str(tmp_path),
                "data": {},
            }
        ).encode()

    lines = completion_lines(
        {"run_id": "r", "functions": []}, tmp_path, Viewer.from_environment({}), read=read
    )
    assert not any(line.startswith("View results:") for line in lines)
    assert any(line.startswith("Results URL (not verified):") for line in lines)
    assert any("serve --runs" in line for line in lines)


def test_no_persisted_identity_no_fake_link(tmp_path: Path) -> None:
    assert completion_lines({}, tmp_path, Viewer.from_environment({})) == []


def test_guard_cross_process_busy_and_release_on_exception(tmp_path: Path) -> None:
    path = tmp_path / "execution.lock"
    script = (
        "from pathlib import Path; from testforge.exec.guard import execution_guard; "
        f"\nwith execution_guard(Path({str(path)!r})): pass"
    )
    with pytest.raises(ValueError):
        with execution_guard(path):
            result = subprocess.run([sys.executable, "-c", script], capture_output=True, text=True)
            assert result.returncode != 0 and "already active" in result.stderr
            raise ValueError("constructed failure")
    with execution_guard(path):
        pass
    assert subprocess.run([sys.executable, "-c", script], capture_output=True).returncode == 0
