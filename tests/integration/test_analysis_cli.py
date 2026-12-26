import json
import subprocess
import sys
from pathlib import Path

from scripts.make_demo_repo import create_demo_repo
from testforge.analysis.pipeline import analyze
from testforge.core.config import load_settings
from testforge.core.migrations import read_event


def test_cli_refuses_implicit_execution(tmp_path: Path) -> None:
    result = subprocess.run(
        [
            sys.executable,
            "-m",
            "testforge.cli",
            "analyze",
            str(tmp_path),
            "--output",
            str(tmp_path / "out"),
        ],
        capture_output=True,
        text=True,
    )
    assert result.returncode != 0
    assert "--trusted-dev" in result.stderr


def test_demo_analysis_persists_rank_factors_preflight_and_current_events(tmp_path: Path) -> None:
    root = tmp_path / "demo"
    create_demo_repo(root, tmp_path / "demo.tar.gz")
    output = tmp_path / "run"
    report = analyze(
        root, output, load_settings(), trusted_dev=True, as_of="2026-10-31T23:59:59+00:00", top_n=3
    )
    assert report["status"] == "analysis_complete"
    assert report["mutation_status"].startswith("unavailable")
    assert report["churn"]["commits_in_window"] == 50
    assert len(report["selected_function_ids"]) == 3
    assert report["ranked"][0]["ranks"]
    exclusions = {f["qualified_name"]: f["exclusion"] for f in report["functions"]}
    assert exclusions["identity"] == "SKIP_TRIVIAL"
    assert exclusions["fetch_status"] == "SKIP_LOW_TESTABILITY"
    events = [
        read_event(json.loads(line)) for line in (output / "events.jsonl").read_text().splitlines()
    ]
    assert any(e.event.value == "PREFLIGHT_OK" for e in events)
    assert all(e.schema_v == 4 for e in events)
    assert all(
        (output / "artifacts" / f"{a.removeprefix('artifact:')}.json").is_file()
        for event in events
        for a in event.evidence
    )
    assert not (root / "generated").exists()
    saved = json.loads((output / "report.json").read_text())
    assert saved["config_hash"] == load_settings().config_hash


def test_baseline_collection_error_escalates_and_never_emits_preflight_ok(tmp_path: Path) -> None:
    root = tmp_path / "repo"
    root.mkdir()
    (root / "a.py").write_text("def f():\n    a=1\n    b=2\n    return a+b\n")
    (root / "tests").mkdir()
    (root / "tests/test_bad.py").write_text("import testforge_dependency_that_does_not_exist\n")
    report = analyze(root, tmp_path / "failed-run", load_settings(), trusted_dev=True)
    assert report["status"] == "environment_failed"
    events = (tmp_path / "failed-run/events.jsonl").read_text()
    assert "ESCALATE_ENVIRONMENT" in events
    assert "PREFLIGHT_OK" not in events


def test_method_only_repository_passes_import_preflight(tmp_path: Path) -> None:
    root = tmp_path / "repo"
    (root / "tests").mkdir(parents=True)
    (root / "a.py").write_text(
        "class Example:\n    def calculate(self, x):\n"
        "        a=x+1\n        b=a*2\n        return b\n"
    )
    (root / "tests/test_a.py").write_text(
        "from a import Example\ndef test_method():\n    assert Example().calculate(1)==4\n"
    )
    report = analyze(root, tmp_path / "method-run", load_settings(), trusted_dev=True)
    assert report["status"] == "analysis_complete"
    assert report["selected_function_ids"] == ["a.py::Example.calculate"]
