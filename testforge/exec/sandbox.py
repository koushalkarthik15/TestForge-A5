"""Disposable-copy dev execution; explicitly not a sandbox for untrusted code."""

import hashlib
import json
import math
import os
import resource
import shutil
import signal
import subprocess
import sys
import tempfile
import time
from pathlib import Path
from typing import Any, Protocol

from pydantic import Field

from testforge.analysis.scanner import permitted_path
from testforge.core.base import Contract
from testforge.core.config import Settings, load_settings


class ExecutionResult(Contract):
    """Measured subprocess evidence; generated code is never called safe."""

    mode: str = "dev mode, not safe for untrusted code"
    command: list[str]
    returncode: int
    timed_out: bool
    wall_seconds: float
    stdout: str
    stderr: str
    protected_unchanged: bool
    writes_blocked: list[str] = Field(default_factory=list)
    tests: dict[str, str] = Field(default_factory=dict)
    failures: list[dict[str, Any]] = Field(default_factory=list)
    collection_errors: list[str] = Field(default_factory=list)
    coverage: dict[str, Any] = Field(default_factory=dict)
    coverage_error: str | None = None


def snapshot(root: Path) -> dict[str, str]:
    """Hash permitted regular files without reading secret files or following symlinks."""
    result = {}
    for directory, dirs, files in os.walk(root, followlinks=False):
        folder = Path(directory)
        dirs[:] = [
            d
            for d in dirs
            if not (folder / d).is_symlink() and permitted_path((folder / d).relative_to(root))
        ]
        for name in files:
            path = folder / name
            relative = path.relative_to(root)
            if not path.is_symlink() and permitted_path(relative):
                result[relative.as_posix()] = hashlib.sha256(path.read_bytes()).hexdigest()
    return result


def run_tests(
    target: Path,
    paths: list[str],
    timeout_s: float,
    *,
    candidate: tuple[str, str] | None = None,
    collect_only: bool = False,
    settings: Settings | None = None,
) -> ExecutionResult:
    """Copy allowed inputs, bound one child process group and collect dev-mode evidence."""
    settings = settings or load_settings()
    target = target.resolve()
    before = snapshot(target)
    if not paths or any(Path(p).is_absolute() or ".." in Path(p).parts for p in paths):
        raise ValueError("Pytest paths must stay inside the disposable repository")
    started = time.perf_counter()
    with tempfile.TemporaryDirectory(prefix="testforge-dev-") as directory:
        base = Path(directory)
        repo, output = base / "repo", base / "output"
        repo.mkdir()
        output.mkdir()
        for name in before:
            dest = repo / name
            dest.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(target / name, dest)
        copied_before = snapshot(repo)
        if candidate is not None:
            name, code = candidate
            if Path(name).name != name or not name.startswith("test_") or not name.endswith(".py"):
                raise ValueError("Candidate must be a test_*.py basename")
            path = repo / "generated" / name
            if path.exists():
                raise FileExistsError("Candidate would overwrite an existing generated test")
            path.parent.mkdir(exist_ok=True)
            path.write_text(code)
        for name in copied_before:
            (repo / name).chmod(0o444)
        (output / "tmp").mkdir()
        environment = {
            "PATH": os.defpath,
            "HOME": str(output),
            "TMPDIR": str(output / "tmp"),
            "PYTHONDONTWRITEBYTECODE": "1",
            "PYTHONHASHSEED": "0",
            "PYTEST_DISABLE_PLUGIN_AUTOLOAD": "1",
            "COVERAGE_CORE": "ctrace",
            "LANG": "C.UTF-8",
        }
        command = [
            sys.executable,
            "-I",
            "-B",
            str(Path(__file__).with_name("_worker.py")),
            str(repo),
            str(output),
            json.dumps(paths),
            "1" if collect_only else "0",
        ]

        def limits() -> None:
            resource.setrlimit(resource.RLIMIT_CORE, (0, 0))
            memory = settings.sandbox_memory_mb * 1024 * 1024
            resource.setrlimit(resource.RLIMIT_AS, (memory, memory))
            size = settings.sandbox_output_mb * 1024 * 1024
            resource.setrlimit(resource.RLIMIT_FSIZE, (size, size))
            cpu = max(1, math.ceil(timeout_s))
            resource.setrlimit(resource.RLIMIT_CPU, (cpu, cpu + 1))

        timed_out = False
        with (
            (output / "stdout.txt").open("w") as stdout,
            (output / "stderr.txt").open("w") as stderr,
        ):
            process = subprocess.Popen(
                command,
                cwd=repo,
                env=environment,
                stdout=stdout,
                stderr=stderr,
                start_new_session=True,
                preexec_fn=limits,
            )
            try:
                process.wait(timeout=timeout_s)
            except subprocess.TimeoutExpired:
                timed_out = True
            finally:
                # Also terminate background descendants after an otherwise successful parent exit.
                try:
                    os.killpg(process.pid, signal.SIGKILL)
                except ProcessLookupError:
                    pass
                process.wait()
        after = snapshot(repo)
        original_unchanged = snapshot(target) == before
        protected_unchanged = original_unchanged and all(
            after.get(name) == value for name, value in copied_before.items()
        )
        report_path = output / "report.json"
        report = json.loads(report_path.read_text()) if report_path.exists() else {}
        coverage_path = output / "coverage.json"
        raw_coverage = json.loads(coverage_path.read_text()) if coverage_path.exists() else {}
        # Coverage's relative filenames are normally portable; normalize absolute filenames too.
        if "files" in raw_coverage:
            raw_coverage["files"] = {
                str(Path(name).relative_to(repo)) if Path(name).is_absolute() else name: value
                for name, value in raw_coverage["files"].items()
            }
        return ExecutionResult(
            command=command,
            returncode=process.returncode,
            timed_out=timed_out,
            wall_seconds=time.perf_counter() - started,
            stdout=(output / "stdout.txt").read_text(errors="replace"),
            stderr=(output / "stderr.txt").read_text(errors="replace"),
            protected_unchanged=protected_unchanged,
            writes_blocked=report.get("writes_blocked", []),
            tests=report.get("tests", {}),
            failures=report.get("failures", []),
            collection_errors=report.get("collection_errors", []),
            coverage=raw_coverage,
            coverage_error=report.get("coverage_error"),
        )


class TestExecutor(Protocol):
    def __call__(
        self,
        target: Path,
        paths: list[str],
        timeout_s: float,
        *,
        candidate: tuple[str, str] | None = None,
        collect_only: bool = False,
        settings: Settings | None = None,
    ) -> ExecutionResult: ...
