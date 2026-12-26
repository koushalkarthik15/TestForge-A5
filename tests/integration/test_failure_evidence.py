from pathlib import Path

from testforge.analysis.scanner import scan_repository
from testforge.core.config import load_settings
from testforge.exec.classifier import classify
from testforge.exec.validity import validate_candidate


def test_failures_have_structured_types_and_target_frames(tmp_path: Path) -> None:
    (tmp_path / "a.py").write_text("def f(x):\n    y=10//x\n    z=y+1\n    return z\n")
    settings = load_settings()
    function = scan_repository(tmp_path, settings, {})[0]
    source = validate_candidate(
        tmp_path, "from a import f\ndef test_a():\n    f(0)\n", "test_a.py", settings
    )
    failure = classify(source, function, {"a"})
    assert failure.category == "SOURCE_EXCEPTION"
    assert failure.exception_type == "ZeroDivisionError"
    assert any(frame["file"] == "a.py" for frame in failure.frames)
    mismatch = validate_candidate(
        tmp_path, "from a import f\ndef test_a():\n    assert f(1)==999\n", "test_a.py", settings
    )
    assert classify(mismatch, function, {"a"}).category == "ASSERTION_MISMATCH"
    dependency = validate_candidate(
        tmp_path, "import testforge_nonexistent_dependency\n", "test_a.py", settings
    )
    assert classify(dependency, function, {"a"}).category == "IMPORT_ERROR_THIRD_PARTY"


def test_local_import_and_missing_fixture_have_distinct_routes(tmp_path: Path) -> None:
    (tmp_path / "a.py").write_text("def f(x):\n    a=x+1\n    b=a*2\n    return b\n")
    settings = load_settings()
    function = scan_repository(tmp_path, settings, {})[0]
    local = validate_candidate(tmp_path, "from a import absent\n", "test_a.py", settings)
    assert classify(local, function, {"a"}).category == "IMPORT_ERROR_LOCAL"
    fixture = validate_candidate(
        tmp_path, "def test_a(unknown_fixture):\n    assert True\n", "test_a.py", settings
    )
    assert classify(fixture, function, {"a"}).category == "FIXTURE_ERROR"


def test_literal_call_assertion_has_stable_structured_comparison(tmp_path: Path) -> None:
    from testforge.core.config import load_settings
    from testforge.exec.validity import validate_candidate

    (tmp_path / "sample.py").write_text("def f(x):\n    return x\n")
    result = validate_candidate(
        tmp_path,
        "from sample import f\ndef test_contract():\n    assert f(1)==2\n",
        "test_contract.py",
        load_settings(),
    )
    assert not result.valid and len(result.executions) == 3
    assert [r.failures[0]["actual"] for r in result.executions] == ["1", "1", "1"]
    assert all(r.failures[0]["expected"] == "2" for r in result.executions)
    assert all(r.failures[0]["inputs"] == '{"args": [1], "kwargs": {}}' for r in result.executions)
