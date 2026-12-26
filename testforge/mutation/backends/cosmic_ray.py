"""Small pinned Cosmic Ray adapter; TestForge selects and scores work."""

import hashlib
import json
import shlex
from pathlib import PurePosixPath

from testforge.mutation.container import WarmContainer
from testforge.mutation.runner import Execution, Mutant


class CosmicRay:
    """Discover native mutations and execute exact single-item serial sessions."""

    name = "cosmic-ray"
    version = "8.7.0"

    def __init__(self, sandbox: WarmContainer) -> None:
        self.sandbox = sandbox
        self.file = ""
        self.sequence = 0
        self.session = ""
        self.session_signature = ""
        self.tests: tuple[str, ...] = ()
        self.timeout_s = 0.0

    def config(self, tests: tuple[str, ...], timeout_s: float) -> str:
        """Persist the effective command and local distributor for each session."""
        command = shlex.join(["python", "-B", "/opt/testforge/wrapper.py", *tests])
        return (
            f"[cosmic-ray]\nmodule-path = {json.dumps(self.file)}\n"
            f"timeout = {timeout_s}\nexcluded-modules = []\n"
            f"test-command = {json.dumps(command)}\n"
            '[cosmic-ray.distributor]\nname = "local"\n'
        )

    def discover(
        self, file: str, *, line_range: tuple[int, int] | None = None
    ) -> list[dict[str, object]]:
        """Enumerate native work items without running target tests."""
        path = PurePosixPath(file)
        if path.is_absolute() or ".." in path.parts or path.suffix != ".py":
            raise ValueError("Expected a relative Python source file")
        self.file = file
        self.sandbox.write("/work/config.toml", self.config((), 3600))
        result = self.sandbox.execute(
            ["cosmic-ray", "init", "/work/config.toml", "/work/discovery.sqlite"], 60
        )
        if result.timed_out or "docker-exit=0" != result.native_status:
            raise RuntimeError(f"Cosmic Ray discovery failed: {result.output}")
        command = ["python", "/opt/testforge/bridge.py", "discover", file]
        if line_range is not None:
            command.extend(str(line) for line in line_range)
        result = self.sandbox.execute(command, 60)
        if result.timed_out or result.native_status != "docker-exit=0":
            raise RuntimeError(f"Cosmic Ray listing failed: {result.output}")
        self.sandbox.save("/work/discovery.sqlite", "discovery.sqlite")
        rows: list[dict[str, object]] = json.loads(self.sandbox.read("/work/discovered.json"))
        return rows

    def prepare(self, mutants: list[Mutant], tests: tuple[str, ...], timeout_s: float) -> None:
        """One capped session per source/command/filter identity; reruns get new sessions."""
        config = self.config(tests, timeout_s + 60)
        signature = hashlib.sha256(
            json.dumps(
                {"config": config, "mutants": [m.model_dump() for m in mutants]}, sort_keys=True
            ).encode()
        ).hexdigest()
        if signature == self.session_signature:
            return
        self.session_signature = signature
        self.tests = tests
        self.timeout_s = timeout_s
        self.session = "/work/session-" + signature + ".sqlite"
        self.sandbox.write("/work/config.toml", config)
        self.sandbox.write(
            "/work/request.json",
            json.dumps(
                {
                    "session": self.session,
                    "selected": [
                        {"operator": m.native_operator, "occurrence": m.occurrence} for m in mutants
                    ],
                }
            ),
        )
        prepared = self.sandbox.execute(["python", "/opt/testforge/bridge.py", "prepare"], 30)
        if prepared.timed_out or prepared.native_status != "docker-exit=0":
            raise RuntimeError("Capped Cosmic Ray session failed: " + prepared.output)
        self.sandbox.save("/work/config.toml", signature + ".toml")
        self.sandbox.save(self.session, signature + ".sqlite")

    def run(self, mutant: Mutant, tests: tuple[str, ...], timeout_s: float) -> Execution:
        """Run exactly one selected item in the current capped serial session."""
        if not self.session or self.tests != tests or self.timeout_s != timeout_s:
            self.prepare([mutant], tests, timeout_s)
        self.sequence += 1
        prefix = f"execution-{self.sequence:04d}"
        self.sandbox.write(
            "/work/request.json",
            json.dumps(
                {
                    "session": self.session,
                    "operator": mutant.native_operator,
                    "occurrence": mutant.occurrence,
                }
            ),
        )
        result = self.sandbox.execute(["python", "/opt/testforge/bridge.py", "run"], timeout_s)
        if not result.timed_out and result.native_status == "docker-exit=0":
            native = json.loads(self.sandbox.read("/work/result.json"))
            result.output = native["output"]
            result.native_status = native["worker_outcome"] + "/" + native["native_status"]
            result.native_diff = native["native_diff"]
            self.sandbox.save("/work/result.json", prefix + ".json")
        self.sandbox.save(self.session, self.session_signature + ".sqlite")
        self.sandbox.write("/work/repo/" + mutant.file, mutant.original)
        return result
