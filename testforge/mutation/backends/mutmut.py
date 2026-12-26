"""Pinned native mutmut discovery and exact-ID execution with wrapper evidence."""

import difflib
import json
from pathlib import PurePosixPath

from testforge.mutation.backends.source import SourceRunner
from testforge.mutation.runner import Execution, Mutant, normalize


class Mutmut(SourceRunner):
    name = "mutmut"
    version = "3.8.1"

    def discover(
        self, file: str, *, line_range: tuple[int, int] | None = None
    ) -> list[dict[str, object]]:
        path = PurePosixPath(file)
        if path.is_absolute() or ".." in path.parts or path.suffix != ".py":
            raise ValueError("Expected a relative Python source file")
        self.file = file
        self.sandbox.write(
            "/work/mutmut-request.json", json.dumps(dict(action="discover", file=file))
        )
        result = self.sandbox.execute(["python", "/opt/testforge/mutmut_bridge.py"], 120)
        if result.timed_out or result.native_status != "docker-exit=0":
            raise RuntimeError("mutmut discovery failed: " + result.output)
        rows: list[dict[str, object]] = json.loads(self.sandbox.read("/work/discovered.json"))
        source = self.sandbox.read("/work/repo/" + file)
        for row in rows:
            changed = [
                (i + 1, max(j, i + 1))
                for tag, i, j, _, _ in difflib.SequenceMatcher(
                    None, source.splitlines(), str(row["mutated"]).splitlines(), autojunk=False
                ).get_opcodes()
                if tag != "equal"
            ]
            if changed:
                row["start"], row["end"] = changed[0][0], changed[-1][1]
        self.save_discovery(rows)
        return rows

    def run(self, mutant: Mutant, tests: tuple[str, ...], timeout_s: float) -> Execution:
        if (mutant.native_operator, mutant.occurrence) not in self.selected:
            raise ValueError("Mutant was not selected for this execution")
        self.sequence += 1
        path = "/work/repo/" + mutant.file
        original = self.sandbox.read(path)
        if original != mutant.original:
            raise RuntimeError("Mutation source changed since discovery")
        self.sandbox.write(
            "/work/mutmut-request.json",
            json.dumps(
                dict(
                    action="run",
                    timeout_s=timeout_s,
                    file=mutant.file,
                    native_id=mutant.native_operator,
                    mutated=mutant.mutated,
                    tests=tests,
                )
            ),
        )
        try:
            raw = self.sandbox.execute(["python", "/opt/testforge/mutmut_bridge.py"], timeout_s)
            if raw.timed_out or raw.native_status != "docker-exit=0":
                return raw
            metadata = json.loads(self.sandbox.read("/work/mutmut-result.json"))
            output = self.sandbox.read("/work/mutmut-output.txt")
            _, wrapper_exit = normalize(output, False, "")
            if (
                metadata["native_id"] != mutant.native_operator
                or metadata["exit_code"] != wrapper_exit
            ):
                raise RuntimeError("mutmut metadata disagrees with exact-ID wrapper result")
            self.sandbox.save("/work/mutmut-result.json", f"mutmut-{self.sequence:04d}.json")
            return Execution(
                output=output,
                timed_out=False,
                duration_s=raw.duration_s,
                native_status=f"mutmut-exit={metadata['exit_code']}",
                native_diff=metadata["native_diff"],
            )
        finally:
            self.sandbox.write(path, original)
