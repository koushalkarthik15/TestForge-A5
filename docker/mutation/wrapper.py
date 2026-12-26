"""Pytest boundary: structured test evidence followed by the final exit marker."""

import json
import sys
from pathlib import Path

import pytest


class Report:
    def __init__(self):
        self.tests = []
        self.covered = {}
        self.file_lines = {}
        self.failed = None
        self.phase = None
        self.warning_policy = {
            "schema_v": 1,
            "config_file": None,
            "repository_filters": [],
            "command_line_filters": [],
            "interpreter_filters": [],
        }
        self.collection_errors = []

    def pytest_configure(self, config):
        source = config.inipath
        if source is not None:
            source = Path(source)
            source = (
                str(source.relative_to("/work/repo"))
                if source.is_relative_to("/work/repo")
                else str(source)
            )
        self.warning_policy = {
            "schema_v": 1,
            "config_file": source,
            "repository_filters": list(config.getini("filterwarnings")),
            "command_line_filters": list(config.getoption("pythonwarnings") or []),
            "interpreter_filters": list(sys.warnoptions),
        }

    def pytest_collectreport(self, report):
        if report.failed:
            crash = getattr(report.longrepr, "reprcrash", None)
            self.collection_errors.append(
                {
                    "nodeid": report.nodeid,
                    "message": str(getattr(crash, "message", report.longrepr)),
                    "path": str(getattr(crash, "path", "")),
                }
            )

    def pytest_collection_finish(self, session):
        self.tests = [item.nodeid for item in session.items]

    def trace(self, frame, event, arg):
        filename = frame.f_code.co_filename
        if not filename.startswith("/work/repo/"):
            return None
        if event == "line":
            lines = self.file_lines.get(filename)
            if lines is None:
                relative = str(Path(filename).relative_to("/work/repo"))
                lines = self.covered.setdefault(relative, set())
                self.file_lines[filename] = lines
            lines.add(frame.f_lineno)
        return self.trace

    def pytest_runtest_call(self, item):
        sys.settrace(self.trace)

    def pytest_runtest_teardown(self, item):
        sys.settrace(None)

    def pytest_runtest_logreport(self, report):
        if report.failed:
            self.failed = report.nodeid
            self.phase = report.when


sys.path[:0] = ["/work/repo/src", "/work/repo"]
report = Report()
code = int(pytest.main(["-x", "-q", "-p", "no:cacheprovider", *sys.argv[1:]], plugins=[report]))
# Setup/teardown failures are execution errors, never detected mutation kills.
if code == 1 and (report.collection_errors or report.phase != "call"):
    code = 3
print(
    "TESTFORGE_REPORT="
    + json.dumps(
        dict(
            tests=report.tests,
            failed=report.failed,
            phase=report.phase,
            warning_policy=report.warning_policy,
            collection_errors=report.collection_errors,
            covered={p: sorted(lines) for p, lines in report.covered.items()},
        )
    ),
    flush=True,
)
print("TESTFORGE_PYTEST_EXIT=" + str(code), flush=True)
sys.exit(code)
