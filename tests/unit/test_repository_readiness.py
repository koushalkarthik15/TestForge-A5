"""Readiness evidence must be safe, precise and persist blocked preparation."""

import json
import subprocess
from types import SimpleNamespace

import pytest

from testforge.core.config import load_settings


@pytest.fixture(autouse=True)
def controlled_runtime(monkeypatch):
    monkeypatch.setattr(
        "testforge.gen.tf_pipeline.inspect_runtime",
        lambda *args: {"python": "3.12.10", "packages": {}, "marker_environment": {}},
    )


def test_static_inputs_hash_without_reading_secret_or_symlink(tmp_path):
    from testforge.exec.readiness import Readiness

    target = tmp_path / "repo"
    target.mkdir()
    (target / "pyproject.toml").write_text('[project]\nname = "sample"\n')
    (target / ".env").write_text("PRIVATE=do-not-copy")
    (target / "requirements.txt").symlink_to(target / ".env")
    (target / "src").mkdir()
    readiness = Readiness(target, tmp_path / "result", load_settings())
    value = json.loads((tmp_path / "result/readiness.json").read_text())
    assert value["schema_v"] == 1
    assert value["layout"] == "src"
    assert list(value["preparation_inputs"]) == ["pyproject.toml"]
    assert "do-not-copy" not in json.dumps(value)
    assert readiness.path == tmp_path / "result/readiness.json"


def test_existing_output_and_invalid_target_are_rejected(tmp_path):
    from testforge.exec.readiness import Readiness

    with pytest.raises(ValueError, match="repository"):
        Readiness(tmp_path / "missing", tmp_path / "out", load_settings())
    (tmp_path / "repo").mkdir()
    output = tmp_path / "out"
    output.mkdir()
    with pytest.raises(FileExistsError):
        Readiness(tmp_path / "repo", output, load_settings())
    assert not (output / "readiness.json").exists()


def test_analysis_diagnostic_uses_structured_missing_module(tmp_path):
    from testforge.exec.readiness import Readiness

    target = tmp_path / "repo"
    target.mkdir()
    readiness = Readiness(target, tmp_path / "out", load_settings())
    analysis = {
        "status": "environment_failed",
        "baseline": {
            "execution": {
                "failures": [
                    {
                        "exception_type": "ModuleNotFoundError",
                        "missing_module": "pytest_example",
                        "traceback": "private-data-must-not-be-copied",
                    }
                ]
            }
        },
    }
    message = readiness.analysis_failure(analysis)
    assert "pytest_example" in message
    assert "private-data" not in message
    readiness.block("analysis_preflight", message, "Check declared test dependencies.")
    stored = json.loads(readiness.path.read_text())
    assert stored["status"] == "blocked"
    assert stored["provider_requests_during_readiness"] == 0


@pytest.mark.parametrize(
    "failure",
    [
        FileNotFoundError(2, "missing", "docker"),
        subprocess.TimeoutExpired(["docker", "image", "inspect"], 30),
        subprocess.CalledProcessError(1, ["docker"], stderr="private-server-output"),
    ],
)
def test_full_entrypoint_retains_readiness_on_docker_failure(tmp_path, monkeypatch, failure):
    from testforge.gen import tf_pipeline

    target = tmp_path / "repo"
    target.mkdir()
    output = tmp_path / "output"

    def fail(*args, **kwargs):
        raise failure

    monkeypatch.setattr(subprocess, "run", fail)
    provider = SimpleNamespace(directory=tmp_path / "recordings")
    with pytest.raises(RuntimeError, match="readiness.json"):
        tf_pipeline.generate_tf(target, output, load_settings(), provider=provider, model="test")
    data = json.loads((output / "readiness.json").read_text())
    assert data["status"] == "blocked"
    assert data["checks"][-1]["stage"] == "execution_image"
    assert "private-server-output" not in json.dumps(data)


def test_analysis_exception_preserves_evidence_without_provider_calls(tmp_path, monkeypatch):
    from testforge.gen import tf_pipeline

    target = tmp_path / "repo"
    target.mkdir()
    output = tmp_path / "output"
    monkeypatch.setattr(subprocess, "run", lambda *a, **kw: SimpleNamespace(stdout="sha256:test"))
    monkeypatch.setattr(tf_pipeline.BackendRegistry, "require", lambda *a: None)
    monkeypatch.setattr(tf_pipeline, "analyze", lambda *a, **kw: {"status": "environment_failed"})
    provider = SimpleNamespace(directory=tmp_path / "recordings")
    with pytest.raises(RuntimeError, match="analysis"):
        tf_pipeline.generate_tf(target, output, load_settings(), provider=provider, model="test")
    data = json.loads((output / "readiness.json").read_text())
    assert data["status"] == "blocked"
    assert data["checks"][-1]["stage"] == "analysis_preflight"
    assert data["provider_requests_during_readiness"] == 0


def test_certification_failure_is_recorded_before_analysis(tmp_path, monkeypatch):
    from testforge.gen import tf_pipeline

    target = tmp_path / "repo"
    target.mkdir()
    output = tmp_path / "output"
    monkeypatch.setattr(
        subprocess, "run", lambda *a, **kw: SimpleNamespace(stdout="sha256:unapproved")
    )
    with pytest.raises(RuntimeError, match="certification"):
        tf_pipeline.generate_tf(
            target, output, load_settings(), provider=SimpleNamespace(), model="test"
        )
    value = json.loads((output / "readiness.json").read_text())
    assert value["checks"][-1]["stage"] == "backend_certification"
    assert value["status"] == "blocked"
    assert not (output / "analysis").exists()


def test_raised_analysis_error_retains_safe_diagnostic(tmp_path, monkeypatch):
    from testforge.gen import tf_pipeline

    target = tmp_path / "repo"
    target.mkdir()
    output = tmp_path / "output"
    monkeypatch.setattr(subprocess, "run", lambda *a, **kw: SimpleNamespace(stdout="sha256:test"))
    monkeypatch.setattr(tf_pipeline.BackendRegistry, "require", lambda *a: None)

    def fail(*args, **kwargs):
        raise RuntimeError("private-server-diagnostic")

    monkeypatch.setattr(tf_pipeline, "analyze", fail)
    with pytest.raises(RuntimeError, match="analysis evidence|analysis and isolated-analysis"):
        tf_pipeline.generate_tf(
            target, output, load_settings(), provider=SimpleNamespace(), model="test"
        )
    stored = (output / "readiness.json").read_text()
    assert "private-server-diagnostic" not in stored
    assert json.loads(stored)["status"] == "blocked"


def test_ready_status_keeps_unassessed_checks_explicit(tmp_path):
    from testforge.exec.readiness import Readiness

    target = tmp_path / "repo"
    target.mkdir()
    value = Readiness(target, tmp_path / "out", load_settings())
    value.passed("analysis_preflight", {"report": "analysis/report.json"})
    value.ready()
    stored = json.loads(value.path.read_text())
    assert stored["status"] == "ready_for_generation"
    assert "Pre-generation mutation health" in stored["not_assessed"]
    assert stored["checks"][0]["report"] == "analysis/report.json"


def test_baseline_timeout_has_specific_diagnostic(tmp_path):
    from testforge.exec.readiness import Readiness

    target = tmp_path / "repo"
    target.mkdir()
    value = Readiness(target, tmp_path / "out", load_settings())
    assert "timeout" in value.analysis_failure({"baseline": {"execution": {"timed_out": True}}})


def test_unreadable_preparation_input_retains_blocked_artifact(tmp_path, monkeypatch):
    from pathlib import Path

    from testforge.exec.readiness import Readiness

    target = tmp_path / "repo"
    target.mkdir()
    metadata = target / "pyproject.toml"
    metadata.write_text("[project]\n")
    original = Path.read_bytes

    def read(path):
        if path == metadata:
            raise PermissionError("private-path-diagnostic")
        return original(path)

    monkeypatch.setattr(Path, "read_bytes", read)
    with pytest.raises(RuntimeError, match="permissions"):
        Readiness(target, tmp_path / "output", load_settings())
    stored = json.loads((tmp_path / "output/readiness.json").read_text())
    assert stored["status"] == "blocked"
    assert stored["checks"][-1]["stage"] == "repository_inputs"
    assert "private-path-diagnostic" not in json.dumps(stored)


def test_active_hidden_pytest_config_has_actionable_copy_policy_message(tmp_path):
    from testforge.exec.readiness import Readiness

    target = tmp_path / "repo"
    target.mkdir()
    (target / ".pytest.ini").write_text("[pytest]\nfilterwarnings = error\n")
    with pytest.raises(RuntimeError, match="copy-policy"):
        Readiness(target, tmp_path / "out", load_settings())
    data = json.loads((tmp_path / "out/readiness.json").read_text())
    assert data["checks"][-1]["stage"] == "project_metadata"


@pytest.mark.parametrize("mode,expected_downloads", [("replay", 0), ("live-record", 1)])
def test_missing_dependencies_acquire_only_in_live_mode(
    tmp_path, monkeypatch, mode, expected_downloads
):
    from testforge.gen import tf_pipeline

    target = tmp_path / "repo"
    target.mkdir()
    (target / "pyproject.toml").write_text('[project]\ndependencies = ["demo==1"]\n')
    output = tmp_path / "out"
    monkeypatch.setattr(
        subprocess, "run", lambda *a, **kw: SimpleNamespace(stdout="sha256:" + "a" * 64)
    )
    monkeypatch.setattr(tf_pipeline.BackendRegistry, "require", lambda *a: None)
    downloaded = []

    def acquire(*args):
        downloaded.append(args)
        return {"identity": "wheel-lock-identity"}

    monkeypatch.setattr("testforge.exec.wheels.acquire_wheels", acquire)

    def stop_before_install(*args, **kwargs):
        raise RuntimeError("Fixture stops before installation")

    monkeypatch.setattr("testforge.exec.prepared.build_prepared_image", stop_before_install)
    with pytest.raises(RuntimeError):
        tf_pipeline.generate_tf(
            target, output, load_settings(), provider=SimpleNamespace(), model="test", mode=mode
        )
    assert len(downloaded) == expected_downloads
    data = json.loads((output / "readiness.json").read_text())
    if expected_downloads:
        assert data["checks"][-1]["stage"] == "dependency_preparation"
    assert data["status"] == "blocked"
    assert not (output / "analysis").exists()
