"""Structured validity/coverage execution in the approved warm Docker boundary."""

import json
from pathlib import Path, PurePosixPath
from typing import Any

from testforge.core.config import Settings, load_settings
from testforge.exec.sandbox import ExecutionResult
from testforge.mutation.container import WarmContainer


class IsolatedSession:
    """Reuse one function container; temporary candidates never become accepted implicitly."""

    def __init__(self, sandbox: WarmContainer) -> None:
        self.sandbox = sandbox
        self.sequence = 0
        self.sandbox.write("/work/worker.py", Path(__file__).with_name("_worker.py").read_text())

    def __call__(
        self,
        target: Path,
        paths: list[str],
        timeout_s: float,
        *,
        candidate: tuple[str, str] | None = None,
        collect_only: bool = False,
        settings: Settings | None = None,
    ) -> ExecutionResult:
        relative = "generated/" + candidate[0] if candidate else None
        if candidate and relative:
            self.add_test(relative, candidate[1])
        try:
            return self.run(paths, timeout_s, collect_only=collect_only)
        finally:
            if relative:
                self.remove_candidate(relative)

    def files(self) -> dict[str, str]:
        raw = self.sandbox.docker(
            "exec",
            self.sandbox.name,
            "python",
            "-c",
            "import pathlib,hashlib,json; root=pathlib.Path('/work/repo'); "
            "print(json.dumps({str(p.relative_to(root)):hashlib.sha256(p.read_bytes()).hexdigest() "
            "for p in root.rglob('*') if p.is_file() and not p.is_symlink()}))",
        )
        result: dict[str, str] = json.loads(raw)
        return result

    def add_test(self, relative: str, source: str) -> None:
        path = PurePosixPath(relative)
        if (
            path.parent != PurePosixPath("generated")
            or not path.name.startswith("test_")
            or path.suffix != ".py"
        ):
            raise ValueError("Only new generated/test_*.py files are allowed")
        if relative in self.files():
            raise ValueError("Generated tests are append-only")
        self.sandbox.docker(
            "exec",
            self.sandbox.name,
            "python",
            "-c",
            "import pathlib; pathlib.Path('/work/repo/generated').mkdir(exist_ok=True)",
        )
        self.sandbox.write("/work/repo/" + relative, source)

    def remove_candidate(self, relative: str) -> None:
        if PurePosixPath(relative).parent != PurePosixPath("generated"):
            raise ValueError("Only generated candidates may be removed")
        self.sandbox.docker(
            "exec",
            self.sandbox.name,
            "python",
            "-c",
            "import pathlib,sys; pathlib.Path('/work/repo',sys.argv[1]).unlink(missing_ok=True)",
            relative,
        )

    def run(
        self, paths: list[str], timeout_s: float, *, collect_only: bool = False
    ) -> ExecutionResult:
        """The trusted worker emits structured failures and coverage contexts."""
        if not paths or any(
            PurePosixPath(p.split("::")[0]).is_absolute()
            or ".." in PurePosixPath(p.split("::")[0]).parts
            for p in paths
        ):
            raise ValueError("Test paths must stay inside the copied repo")
        self.sequence += 1
        output = f"/work/output-{self.sequence}"
        self.sandbox.docker(
            "exec",
            self.sandbox.name,
            "python",
            "-c",
            "import pathlib,sys; pathlib.Path(sys.argv[1]).mkdir()",
            output,
        )
        before = self.files()
        command = [
            "python",
            "-B",
            "/work/worker.py",
            "/work/repo",
            output,
            json.dumps(paths),
            "1" if collect_only else "0",
        ]
        raw = self.sandbox.execute(command, timeout_s)

        def read(name: str) -> dict[str, Any]:
            present = self.sandbox.docker(
                "exec",
                self.sandbox.name,
                "python",
                "-c",
                "import pathlib,sys; print(pathlib.Path(sys.argv[1]).is_file())",
                output + "/" + name,
            )
            return (
                json.loads(self.sandbox.read(output + "/" + name))
                if present.strip() == "True"
                else {}
            )

        report = read("report.json")
        coverage = read("coverage.json")
        if "files" in coverage:
            coverage["files"] = {
                name.removeprefix("/work/repo/"): data for name, data in coverage["files"].items()
            }
        if before != self.files():
            raise RuntimeError("INVALID: copied source/test files changed during execution")
        status = int(report.get("returncode", 3))
        result = ExecutionResult(
            mode="docker isolated",
            command=command,
            returncode=status,
            timed_out=raw.timed_out,
            wall_seconds=raw.duration_s,
            stdout=raw.output,
            stderr="",
            protected_unchanged=before == self.files(),
            writes_blocked=report.get("writes_blocked", []),
            tests=report.get("tests", {}),
            failures=report.get("failures", []),
            collection_errors=report.get("collection_errors", []),
            coverage=coverage,
            coverage_error=report.get("coverage_error"),
        )
        self.sandbox.save(
            output + "/report.json", f"validation-{self.sequence}.json"
        ) if report else None
        return result


class IsolatedExecutor:
    """Analysis adapter for ephemeral isolated baseline/preflight calls."""

    def __init__(self, artifacts: Path, *, image: str | None = None) -> None:
        self.artifacts = artifacts
        self.image = image
        self.sequence = 0

    def __call__(
        self,
        target: Path,
        paths: list[str],
        timeout_s: float,
        *,
        candidate: tuple[str, str] | None = None,
        collect_only: bool = False,
        settings: Settings | None = None,
    ) -> ExecutionResult:
        self.sequence += 1
        with WarmContainer(
            target,
            settings or load_settings(),
            self.artifacts / f"analysis-{self.sequence}",
            image=self.image,
        ) as sandbox:
            session = IsolatedSession(sandbox)
            if candidate is not None:
                session.add_test("generated/" + candidate[0], candidate[1])
            return session.run(paths, timeout_s, collect_only=collect_only)
