"""Mutation tracing preserves target coverage through untraced external helpers."""

import runpy
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest


@pytest.fixture
def report(monkeypatch, capsys):
    reports = []

    def collect_report(arguments, plugins):
        reports.extend(plugins)
        return 0

    monkeypatch.setattr(pytest, "main", collect_report)
    monkeypatch.setattr(sys, "argv", ["wrapper.py"])
    with pytest.raises(SystemExit) as result:
        runpy.run_path(str(Path("docker/mutation/wrapper.py")))
    assert result.value.code == 0
    capsys.readouterr()
    return reports[0]


def test_trace_caches_normalized_paths_and_skips_external_line_callbacks(report) -> None:
    calls = []

    def counted_path(filename):
        calls.append(filename)
        return Path(filename)

    report.trace.__globals__["Path"] = counted_path
    frame = SimpleNamespace(
        f_code=SimpleNamespace(co_filename="/work/repo/./sample.py"), f_lineno=2
    )
    for _ in range(1000):
        report.trace(frame, "line", None)
    frame.f_lineno = 3
    report.trace(frame, "line", None)
    assert report.covered == {"sample.py": {2, 3}}
    assert calls == ["/work/repo/./sample.py"]
    external = SimpleNamespace(f_code=SimpleNamespace(co_filename="/opt/helper.py"))
    assert report.trace(external, "call", None) is None


def test_external_helper_can_call_a_traced_repository_function(report) -> None:
    target = {}
    external = {}
    exec(
        compile(
            "def target():\n    value = 1\n    return value + 1\n", "/work/repo/./sample.py", "exec"
        ),
        target,
    )
    exec(compile("def helper(call):\n    return call()\n", "/opt/helper.py", "exec"), external)
    sys.settrace(report.trace)
    try:
        assert external["helper"](target["target"]) == 2
    finally:
        sys.settrace(None)
    assert report.covered == {"sample.py": {2, 3}}


def test_wrapper_captures_warning_policy_without_changing_filters(report, monkeypatch):
    import warnings

    before = list(warnings.filters)
    monkeypatch.setattr(sys, "warnoptions", [])
    config = SimpleNamespace(
        inipath=Path("/work/repo/pyproject.toml"),
        getini=lambda name: ["error"],
        getoption=lambda name: [],
    )
    report.pytest_configure(config)
    assert report.warning_policy["config_file"] == "pyproject.toml"
    assert report.warning_policy["repository_filters"] == ["error"]
    assert warnings.filters == before


def test_wrapper_records_collection_diagnostic(report):
    crash = SimpleNamespace(message='SyntaxError: "is" with a literal', path="tools/check_dist.py")
    failed = SimpleNamespace(
        failed=True, nodeid="generated/test_case.py", longrepr=SimpleNamespace(reprcrash=crash)
    )
    report.pytest_collectreport(failed)
    assert report.collection_errors[0]["nodeid"] == "generated/test_case.py"
    assert "SyntaxError" in report.collection_errors[0]["message"]


def test_collection_error_keeps_error_exit_after_a_call_failure(monkeypatch, capsys):
    def mixed_failure(arguments, plugins):
        plugin = plugins[0]
        plugin.pytest_collectreport(
            SimpleNamespace(
                failed=True,
                nodeid="test_bad.py",
                longrepr=SimpleNamespace(
                    reprcrash=SimpleNamespace(message="SyntaxError: invalid syntax", path="bad.py")
                ),
            )
        )
        plugin.pytest_runtest_logreport(
            SimpleNamespace(failed=True, nodeid="test_ok.py::test_f", when="call")
        )
        return 1

    monkeypatch.setattr(pytest, "main", mixed_failure)
    monkeypatch.setattr(sys, "argv", ["wrapper.py"])
    with pytest.raises(SystemExit) as result:
        runpy.run_path(str(Path("docker/mutation/wrapper.py")))
    assert result.value.code == 3
    assert "TESTFORGE_PYTEST_EXIT=3" in capsys.readouterr().out
