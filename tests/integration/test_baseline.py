from pathlib import Path

from testforge.analysis.baseline import collect_baseline
from testforge.analysis.scanner import scan_repository
from testforge.core.config import load_settings


def test_baseline_maps_tests_and_retains_partial_failures(tmp_path: Path) -> None:
    root = tmp_path / "repo"
    root.mkdir()
    (root / "a.py").write_text(
        "def f(x):\n    a=x+1\n    b=a*2\n    return b\n\n"
        "def g(x):\n    a=x+1\n    b=a*3\n    return b\n"
    )
    (root / "tests").mkdir()
    (root / "tests/test_a.py").write_text(
        "from a import f,g\n"
        "def test_pass():\n    assert f(1)==4\n"
        "def test_fail_shared():\n    assert f(1)==999\n"
        "def test_fail_only():\n    assert g(1)==999\n"
    )
    settings = load_settings()
    functions = scan_repository(root, settings, {})
    report = collect_baseline(root, functions, settings)
    assert not report.environment_failed
    assert len(report.failing_tests) == 2
    f = report.functions["a.py::f"]
    g = report.functions["a.py::g"]
    assert f.coverage_gap == 0
    assert not f.only_failing_tests
    assert g.only_failing_tests
    assert g.covered_lines
    assert "tests/test_a.py::test_fail_only" in g.tests


def test_src_layout_imports_work_in_disposable_runner(tmp_path: Path) -> None:
    root = tmp_path / "repo"
    (root / "src").mkdir(parents=True)
    (root / "tests").mkdir()
    (root / "src/math_example.py").write_text("def f(x):\n    y=x+1\n    z=y*2\n    return z\n")
    (root / "tests/test_math.py").write_text(
        "from math_example import f\ndef test_f():\n    assert f(1)==4\n"
    )
    settings = load_settings()
    report = collect_baseline(root, scan_repository(root, settings, {}), settings)
    assert not report.environment_failed
    assert report.functions["src/math_example.py::f"].coverage_gap == 0
