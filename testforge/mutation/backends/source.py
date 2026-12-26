"""Common exact-source execution for isolated mutation backends."""

import json

from testforge.mutation.container import WarmContainer
from testforge.mutation.runner import Execution, Mutant


class SourceRunner:
    name: str
    version: str

    def __init__(self, sandbox: WarmContainer) -> None:
        self.sandbox = sandbox
        self.file = ""
        self.sequence = 0
        self.selected: set[tuple[str, int]] = set()

    def save_discovery(self, rows: list[dict[str, object]]) -> None:
        self.sandbox.write("/work/discovered.json", json.dumps(rows))
        self.sandbox.save("/work/discovered.json", "discovered.json")

    def prepare(self, mutants: list[Mutant], tests: tuple[str, ...], timeout_s: float) -> None:
        self.selected = {(m.native_operator, m.occurrence) for m in mutants}

    def run(self, mutant: Mutant, tests: tuple[str, ...], timeout_s: float) -> Execution:
        if (mutant.native_operator, mutant.occurrence) not in self.selected:
            raise ValueError("Mutant was not selected for this execution")
        self.sequence += 1
        path = "/work/repo/" + mutant.file
        original = self.sandbox.read(path)
        if original != mutant.original:
            raise RuntimeError("Mutation source changed since discovery")
        try:
            self.sandbox.write(path, mutant.mutated)
            return self.sandbox.execute(
                ["python", "-B", "/opt/testforge/wrapper.py", *tests], timeout_s
            )
        finally:
            self.sandbox.write(path, original)
