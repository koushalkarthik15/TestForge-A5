"""Deterministic terminal setup and progress, without execution or provider calls."""

import argparse
import io
import json

import pytest

from testforge.cli.interactive import complete_run_arguments
from testforge.cli.progress import ProgressDisplay, progress_line


def test_noninteractive_missing_arguments_never_prompts(monkeypatch):
    monkeypatch.setattr("sys.stdin", io.StringIO(""))
    with pytest.raises(ValueError, match="interactive terminal"):
        complete_run_arguments(argparse.Namespace(target=None, output=None, cache=None))


def test_complete_arguments_unchanged(tmp_path):
    args = argparse.Namespace(target=tmp_path, output=tmp_path / "out", cache=tmp_path / "cache")
    complete_run_arguments(args)
    assert args.output == tmp_path / "out"


def test_progress_has_no_invented_percentage():
    text = progress_line("Mutation verification", 12, set(), None, 0)
    assert "Mutation verification" in text and "12s" in text
    assert "%" not in text
    assert "1/2 functions" in progress_line("Checking", 2, {"a"}, 2, 0)


def test_partial_event_is_retried_and_plain_output_has_no_escape(tmp_path):
    stream = io.StringIO()
    display = ProgressDisplay(tmp_path, total=1, stream=stream)
    event = {"event": "FUNCTION_FINISHED", "function_id": "sample.py::f"}
    path = tmp_path / "events.jsonl"
    path.write_text(json.dumps(event))
    display.update()
    assert not display.completed
    with path.open("a") as out:
        out.write("\n")
    display.update()
    assert display.completed == {"sample.py::f"}
    assert "\x1b" not in stream.getvalue()
    display.update()
    assert len(display.completed) == 1


def test_saved_profile_defaults_and_confirmation(tmp_path, monkeypatch):
    import testforge.cli.interactive as wizard

    target = tmp_path / "target"
    target.mkdir()
    cache = tmp_path / "cache"
    cache.mkdir()
    (cache / "response.json").write_text("{}")
    config = tmp_path / "experiment.yaml"
    config.write_text("tau: 0.85\n")
    profile = {
        "name": "Saved example",
        "target": str(target),
        "cache": str(cache),
        "config": str(config),
        "output_root": str(tmp_path / "runs"),
        "function_ids": ["sample.py::f"],
        "provider": "groq",
        "model": "openai/gpt-oss-120b",
        "as_of": "2026-11-05T00:00:00+00:00",
    }
    monkeypatch.setattr(wizard, "load_profiles", lambda: [profile])
    monkeypatch.setattr(
        wizard,
        "replay_options",
        lambda cache: [
            {"name": "cosmic-ray", "available": True, "enabled": True, "reason": "ready"}
        ],
    )
    monkeypatch.setattr("sys.stdin", type("Terminal", (), {"isatty": lambda self: True})())
    answers = iter(["1", "", "y"])
    monkeypatch.setattr("builtins.input", lambda prompt: next(answers))
    args = argparse.Namespace(target=None, output=None, cache=None)
    complete_run_arguments(args)
    assert args.mode == "replay" and args.mutation_backend == "cosmic-ray"
    assert args.function_ids == ["sample.py::f"]
    assert args.output.parent == tmp_path / "runs"
    assert not args.output.exists()


def test_cancel_does_not_create_output(tmp_path, monkeypatch):
    import testforge.cli.interactive as wizard

    monkeypatch.setattr("sys.stdin", type("Terminal", (), {"isatty": lambda self: True})())
    monkeypatch.setattr(wizard, "load_profiles", lambda: [])
    monkeypatch.setattr("builtins.input", lambda prompt: (_ for _ in ()).throw(EOFError()))
    with pytest.raises(ValueError, match="cancelled"):
        complete_run_arguments(argparse.Namespace(target=None, output=None, cache=None))


def test_declining_confirmation_preserves_files(tmp_path, monkeypatch):
    import testforge.cli.interactive as wizard

    target = tmp_path / "target"
    target.mkdir()
    cache = tmp_path / "cache"
    cache.mkdir()
    (cache / "response.json").write_text("{}")
    config = tmp_path / "settings.yaml"
    config.write_text("tau: 0.85\n")
    monkeypatch.setattr(
        wizard,
        "load_profiles",
        lambda: [
            {
                "name": "Saved",
                "target": str(target),
                "cache": str(cache),
                "config": str(config),
                "output_root": str(tmp_path / "runs"),
                "function_ids": ["a.py::f"],
                "provider": "groq",
                "model": "example",
                "as_of": None,
            }
        ],
    )
    monkeypatch.setattr(
        wizard,
        "replay_options",
        lambda cache: [{"name": "cosmic-ray", "available": True, "enabled": True}],
    )
    monkeypatch.setattr("sys.stdin", type("Terminal", (), {"isatty": lambda self: True})())
    answers = iter(["1", "", "n"])
    monkeypatch.setattr("builtins.input", lambda prompt: next(answers))
    with pytest.raises(ValueError, match="cancelled"):
        complete_run_arguments(argparse.Namespace(target=None, output=None, cache=None))
    assert not (tmp_path / "runs").exists()


def test_progress_thread_closes_after_error(tmp_path):
    display = ProgressDisplay(tmp_path, total=None, stream=io.StringIO())
    with pytest.raises(RuntimeError), display:
        raise RuntimeError("constructed execution failure")
    assert display.thread is not None and not display.thread.is_alive()


def test_partial_arguments_do_not_open_wizard(tmp_path):
    with pytest.raises(ValueError, match="together"):
        complete_run_arguments(argparse.Namespace(target=tmp_path, output=None, cache=None))


def test_custom_live_requires_finite_budget(tmp_path, monkeypatch):
    import testforge.cli.interactive as wizard

    target = tmp_path / "target"
    target.mkdir()
    config = tmp_path / "settings.yaml"
    config.write_text("max_llm_calls: null\nmax_total_tokens: null\n")
    monkeypatch.setattr("sys.stdin", type("Terminal", (), {"isatty": lambda self: True})())
    monkeypatch.setattr(wizard, "load_profiles", lambda: [])
    monkeypatch.setattr(
        wizard,
        "replay_options",
        lambda cache: [{"name": "cosmic-ray", "available": False, "enabled": True}],
    )
    answers = iter(
        [
            "1",
            "2",
            str(target),
            str(tmp_path / "cache"),
            str(config),
            str(tmp_path / "runs"),
            "1",
            "",
            "",
            "",
            "1",
        ]
    )
    monkeypatch.setattr("builtins.input", lambda prompt: next(answers))
    with pytest.raises(ValueError, match="finite"):
        complete_run_arguments(argparse.Namespace(target=None, output=None, cache=None))
    assert not (tmp_path / "cache").exists()
    assert not (tmp_path / "runs").exists()


def test_invalid_profile_is_reported(tmp_path, monkeypatch):
    import testforge.cli.interactive as wizard

    (tmp_path / "config").mkdir()
    (tmp_path / "config/run_profiles.yaml").write_text("- name: incomplete\n")
    monkeypatch.setattr(wizard, "ROOT", tmp_path)
    with pytest.raises(ValueError, match="requires"):
        wizard.load_profiles()


def test_malformed_profile_yaml_is_actionable(tmp_path, monkeypatch):
    import testforge.cli.interactive as wizard

    (tmp_path / "config").mkdir()
    (tmp_path / "config/run_profiles.yaml").write_text("[malformed: [\n")
    monkeypatch.setattr(wizard, "ROOT", tmp_path)
    with pytest.raises(ValueError, match="Invalid run profile YAML"):
        wizard.load_profiles()


def test_empty_mutant_set_has_an_explicit_na_reason():
    from testforge.cli.progress import result_lines

    snapshot = {
        "function_id": "sample.py::f",
        "function_source_hash": "source",
        "backend": "cosmic-ray",
        "backend_version": "8.7.0",
        "source_hash": "source",
        "selected_tests": [],
        "selected_keys": [],
        "results": [],
    }
    report = {
        "status": "completed",
        "network_calls": 0,
        "functions": [
            {
                "function_id": "sample.py::f",
                "status": "DONE_PARTIAL",
                "reason_code": "ESCALATE_RETRY_CAP",
                "accepted_tests": [],
                "mutation_current": snapshot,
            }
        ],
    }
    output = "\n".join(result_lines(report, 1))
    assert "no eligible mutants after filtering" in output
    assert "Mutation raw score 0" not in output


def test_result_displays_stored_selection_scope():
    from testforge.cli.progress import result_lines

    report = {
        "status": "completed",
        "network_calls": 0,
        "functions": [],
        "selection": {
            "mode": "automatic",
            "scope": {"roots": ["library"], "basis": "setuptools declaration"},
        },
    }
    assert "Selection automatic | Scope library (setuptools declaration)" in result_lines(report, 1)
