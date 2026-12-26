from pathlib import Path

from testforge.core.config import load_settings
from testforge.exec.sandbox import run_tests
from testforge.exec.validity import validate_candidate


def target(tmp_path: Path) -> Path:
    root = tmp_path / "target"
    root.mkdir()
    (root / "a.py").write_text(
        "def f(x):\n    y = x + 1\n    if y > 0:\n        return y\n    return 0\n"
    )
    (root / "tests").mkdir()
    (root / "tests/test_a.py").write_text(
        "from a import f\n\ndef test_f():\n    assert f(1) == 2\n"
    )
    return root


def test_disposable_runner_collects_branch_and_test_context_evidence(tmp_path: Path) -> None:
    root = target(tmp_path)
    result = run_tests(root, ["tests"], timeout_s=10)
    assert result.returncode == 0
    assert result.mode == "dev mode, not safe for untrusted code"
    assert result.protected_unchanged
    assert result.tests["tests/test_a.py::test_f"] == "passed"
    data = result.coverage["files"]["a.py"]
    assert data["missing_branches"]
    assert any("tests/test_a.py::test_f" in contexts for contexts in data["contexts"].values())
    assert not (root / ".coverage").exists()


def test_validity_checks_candidate_three_times_without_touching_target(tmp_path: Path) -> None:
    root = target(tmp_path)
    result = validate_candidate(
        root,
        "from a import f\n\ndef test_new():\n    assert f(-2) == 0\n",
        "test_new.py",
        load_settings(),
    )
    assert result.valid
    assert len(result.executions) == 3
    assert not (root / "generated").exists()


def test_runner_records_timeout_and_terminates_child_group(tmp_path: Path) -> None:
    root = target(tmp_path)
    (root / "tests/test_a.py").write_text("import time\n\ndef test_slow():\n    time.sleep(10)\n")
    result = run_tests(root, ["tests"], timeout_s=0.5)
    assert result.timed_out
    assert result.wall_seconds < 5


def test_runner_blocks_and_records_outside_write_even_if_caught(tmp_path: Path) -> None:
    root = target(tmp_path)
    escaped = tmp_path / "escaped.txt"
    (root / "tests/test_a.py").write_text(
        f'def test_write():\n    try:\n        open({str(escaped)!r}, "w").write("bad")\n'
        "    except PermissionError:\n        pass\n"
    )
    result = run_tests(root, ["tests"], timeout_s=10)
    assert result.writes_blocked
    assert not escaped.exists()


def test_candidate_cannot_edit_protected_source(tmp_path: Path) -> None:
    root = target(tmp_path)
    original = (root / "a.py").read_bytes()
    result = validate_candidate(
        root,
        'from pathlib import Path\n\ndef test_write():\n    Path("a.py").write_text("changed")\n',
        "test_write.py",
        load_settings(),
    )
    assert not result.valid
    assert (root / "a.py").read_bytes() == original


def test_missing_dependency_is_a_collection_failure(tmp_path: Path) -> None:
    root = target(tmp_path)
    result = validate_candidate(
        root, "import missing_testforge_fixture_dependency\n", "test_import.py", load_settings()
    )
    assert not result.valid
    assert not result.collection_ok


def test_write_mode_warning_allows_tempfile_output(tmp_path: Path) -> None:
    root = target(tmp_path)
    result = validate_candidate(
        root,
        'def test_write(tmp_path):\n    with open(tmp_path / "ok.txt", "w") as stream:\n'
        '        stream.write("ok")\n    assert (tmp_path / "ok.txt").read_text() == "ok"\n',
        "test_tempfile.py",
        load_settings(),
    )
    assert result.valid
    assert result.safety.reason.value == "SAFETY_WARN"


def test_empty_candidate_cannot_pass_validity(tmp_path: Path) -> None:
    root = target(tmp_path)
    result = validate_candidate(root, "value = 1\n", "test_empty.py", load_settings())
    assert not result.valid and not result.collection_ok


def test_coverage_retains_source_contexts_without_duplicate_function_or_test_reports(
    tmp_path: Path,
) -> None:
    root = target(tmp_path)
    result = run_tests(root, ["tests"], timeout_s=10)
    assert result.returncode == 0
    files = result.coverage["files"]
    assert "tests/test_a.py" not in files
    assert "functions" not in files["a.py"] and "classes" not in files["a.py"]
    assert any("tests/test_a.py::test_f" in ids for ids in files["a.py"]["contexts"].values())
    assert files["a.py"]["missing_branches"]
