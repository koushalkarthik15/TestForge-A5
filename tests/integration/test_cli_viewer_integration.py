"""Constructed CLI transport regression; native handoff has a separate real receipt."""

import sys
from pathlib import Path

import pytest

from testforge.cli.__main__ import main
from testforge.cli.handoff import completion_lines as original
from testforge.exec.guard import execution_guard
from testforge.store.db import RunStore


def test_cli_stored_completion_survives_offline_viewer(tmp_path: Path, monkeypatch, capsys) -> None:
    import testforge.cli.handoff as handoff
    import testforge.gen.tf_pipeline as pipeline

    output = tmp_path / "run"

    def constructed(*args, **kwargs):
        output.mkdir()
        report = {
            "run_id": "constructed-id",
            "status": "completed",
            "network_calls": 0,
            "functions": [
                {
                    "function_id": "sample.py::f",
                    "status": "DONE_PARTIAL",
                    "reason_code": "ESCALATE_RETRY_CAP",
                }
            ],
        }
        store = RunStore(output / "run.sqlite")
        store.save("runs", "constructed-id", report)
        store.close()
        return report

    def offline(*args, **kwargs):
        raise OSError("constructed offline viewer")

    monkeypatch.setattr(pipeline, "generate_tf", constructed)
    monkeypatch.setattr(
        handoff, "completion_lines", lambda r, p, v: original(r, p, v, read=offline)
    )
    monkeypatch.setattr(
        sys,
        "argv",
        [
            "testforge",
            "run",
            str(tmp_path),
            "--output",
            str(output),
            "--cache",
            str(tmp_path / "cache"),
        ],
    )
    main()
    result = capsys.readouterr().out
    assert "Run ID: constructed-id" in result
    assert "Results URL (not verified):" in result and "View results:" not in result
    assert "DONE_PARTIAL (ESCALATE_RETRY_CAP)" in result


def test_cli_early_failure_does_not_print_result_link(tmp_path: Path, monkeypatch, capsys) -> None:
    import testforge.gen.tf_pipeline as pipeline

    def fail(*args, **kwargs):
        raise RuntimeError("constructed preflight failure")

    monkeypatch.setattr(pipeline, "generate_tf", fail)
    monkeypatch.setattr(
        sys,
        "argv",
        [
            "testforge",
            "run",
            str(tmp_path),
            "--output",
            str(tmp_path / "out"),
            "--cache",
            str(tmp_path / "cache"),
        ],
    )
    with pytest.raises(SystemExit) as error:
        main()
    assert error.value.code == 2
    result = capsys.readouterr()
    assert "constructed preflight failure" in result.err
    assert "Run ID:" not in result.out and "Results URL" not in result.out


def test_full_pipeline_rejects_busy_before_image_or_analysis(tmp_path: Path, monkeypatch) -> None:
    import subprocess

    from testforge.core.config import load_settings
    from testforge.gen.llm.replay import ReplayProvider
    from testforge.gen.tf_pipeline import generate_tf

    def forbidden(*args, **kwargs):
        raise AssertionError("busy run must not inspect Docker or execute analysis")

    monkeypatch.setattr(subprocess, "run", forbidden)
    with execution_guard(), pytest.raises(RuntimeError, match="already active"):
        generate_tf(
            tmp_path,
            tmp_path / "out",
            load_settings(),
            provider=ReplayProvider(tmp_path / "recordings"),
            model="constructed",
        )


@pytest.mark.parametrize("failure", ["missing", "inspect", "timeout"])
def test_cli_docker_startup_failure_is_actionable(tmp_path, monkeypatch, capsys, failure):
    import subprocess

    import testforge.gen.tf_pipeline as pipeline

    command = [
        "docker",
        "image",
        "inspect",
        "--format",
        "{{.Id}}",
        "testforge-mutation:cosmic-ray-8.7.0",
    ]
    errors = {
        "missing": FileNotFoundError(2, "No such file", "docker"),
        "inspect": subprocess.CalledProcessError(1, command),
        "timeout": subprocess.TimeoutExpired(command, 30),
    }

    def fail(*args, **kwargs):
        raise errors[failure]

    monkeypatch.setattr(pipeline, "generate_tf", fail)
    monkeypatch.setattr(
        sys,
        "argv",
        [
            "testforge",
            "run",
            str(tmp_path),
            "--output",
            str(tmp_path / "out"),
            "--cache",
            str(tmp_path / "cache"),
        ],
    )
    with pytest.raises(SystemExit) as error:
        main()
    assert error.value.code == 2
    result = capsys.readouterr()
    assert "WSL Integration" in result.err
    assert "docker info" in result.err
    assert "mutation image" in result.err
    assert "View results:" not in result.out
    assert not (tmp_path / "out").exists()


def test_cli_budget_stop_explains_limits_and_preserves_error(tmp_path, monkeypatch, capsys):
    import testforge.cli.handoff as handoff
    import testforge.gen.tf_pipeline as pipeline

    output = tmp_path / "run"
    message = "Budget stop before the next writer request. Limiting setting max_total_tokens."
    report = {
        "run_id": "constructed-budget-id",
        "status": "completed",
        "network_calls": 0,
        "effective_config": {"max_total_tokens": 12000, "max_llm_calls": 12},
        "counters": {"input_tokens": 8000, "output_tokens": 1000, "llm_calls": 3},
        "functions": [
            {
                "function_id": "sample.py::f",
                "status": "DONE_PARTIAL",
                "reason_code": "SKIP_BUDGET",
                "accepted_tests": [],
            }
        ],
    }

    def stopped(*args, **kwargs):
        output.mkdir()
        store = RunStore(output / "run.sqlite")
        store.save("runs", "constructed-budget-id", report)
        store.save("llm_calls", "constructed-budget-id", {"error": message})
        store.close()
        return report

    monkeypatch.setattr(pipeline, "generate_tf", stopped)
    monkeypatch.setattr(handoff, "completion_lines", lambda *args: [])
    monkeypatch.setattr(
        sys,
        "argv",
        [
            "testforge",
            "run",
            str(tmp_path),
            "--output",
            str(output),
            "--cache",
            str(tmp_path / "cache"),
        ],
    )
    main()
    text = capsys.readouterr().out
    assert "Total recorded tokens 9,000 / 12,000" in text
    assert message in text
    assert "max_total_tokens" in text and "fresh" in text
