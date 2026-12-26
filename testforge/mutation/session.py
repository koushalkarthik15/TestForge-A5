"""Incremental mutation inside one warm function container, owned by TestForge."""

import ast
import base64
import difflib
import hashlib
import json
import statistics
import time
from collections.abc import Callable
from pathlib import Path
from textwrap import dedent

from testforge.core.config import Settings
from testforge.core.reasons import ReasonCode
from testforge.exec.isolated import IsolatedSession
from testforge.mutation.backends import create_backend
from testforge.mutation.cache import KillMatrix, MutantSetCache, compatibility_key
from testforge.mutation.models import MutationSnapshot
from testforge.mutation.operators import classify, sample
from testforge.mutation.policy import early_stop
from testforge.mutation.runner import (
    Execution,
    Mutant,
    MutantResult,
    canary_normalize,
    execution_reason,
    normalize,
)


class MutationSession:
    """A candidate's mutation evidence stays provisional until commit()."""

    def __init__(
        self,
        execution: IsolatedSession,
        file: str,
        start: int,
        end: int,
        function_id: str,
        settings: Settings,
        cache: Path,
    ) -> None:
        self.started = time.monotonic()
        self.execution = execution
        self.sandbox = execution.sandbox
        self.backend = create_backend(settings.mutation_backend, self.sandbox)
        self.settings = settings
        self.file, self.start, self.end, self.function_id = file, start, end, function_id
        self.source = self.sandbox.read("/work/repo/" + file)
        self.source_hash = hashlib.sha256(self.source.encode()).hexdigest()
        files = execution.files()
        original_tests = {
            name: digest
            for name, digest in files.items()
            if name.startswith(("tests/", "test/", "generated/"))
            or Path(name).name.startswith("test_")
        }
        self.compatibility = compatibility_key(
            self.source_hash,
            hashlib.sha256(json.dumps(original_tests, sort_keys=True).encode()).hexdigest(),
            self.backend.name,
            self.backend.version,
            hashlib.sha256(Path(__file__).with_name("operators.py").read_bytes()).hexdigest(),
            settings.llm_seed,
            settings.mutant_cap,
            image_id=self.sandbox.image_id,
        )
        cache.mkdir(parents=True, exist_ok=True)
        self.matrix = KillMatrix(cache / "kill-matrix.sqlite")
        sets = MutantSetCache(cache / "sets")
        self.set_cache_hit = False
        cached = (
            sets.get(self.compatibility + hashlib.sha256(function_id.encode()).hexdigest())
            if self.backend.name == "cosmic-ray"
            else None
        )
        if cached:
            rows, database = cached
            self.mutants = [Mutant.model_validate(row) for row in rows]
            self.sandbox.write("/work/discovery.b64", base64.b64encode(database).decode())
            self.sandbox.docker(
                "exec",
                self.sandbox.name,
                "python",
                "-c",
                "import pathlib,base64; pathlib.Path('/work/discovery.sqlite').write_bytes("
                "base64.b64decode(pathlib.Path('/work/discovery.b64').read_text()))",
            )
            self.backend.file = file
            self.set_cache_hit = True
        else:
            owner = next(
                n
                for n in ast.walk(ast.parse(self.source))
                if isinstance(n, ast.FunctionDef) and n.lineno == start
            )
            nested = {
                line
                for n in ast.walk(owner)
                if n is not owner
                and isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef))
                for line in range(n.lineno, (n.end_lineno or n.lineno) + 1)
            }
            candidates = []
            for row in self.backend.discover(file, line_range=(start, end)):
                group = classify(self.source, str(row["mutated"]), start, end)
                if (
                    group
                    and not set(range(int(str(row["start"])), int(str(row["end"])) + 1)) & nested
                ):
                    candidates.append(
                        Mutant.create(
                            file,
                            str(row["operator"]),
                            int(str(row["occurrence"])),
                            int(str(row["start"])),
                            int(str(row["end"])),
                            group,
                            self.source,
                            str(row["mutated"]),
                        )
                    )
            self.mutants = sample(candidates, settings.mutant_cap, settings.llm_seed, function_id)
            if self.backend.name == "cosmic-ray":
                sets.put(
                    self.compatibility + hashlib.sha256(function_id.encode()).hexdigest(),
                    [m.model_dump() for m in self.mutants],
                    (self.sandbox.artifacts / "discovery.sqlite").read_bytes(),
                )
        self.observe: Callable[[str, dict[str, object], ReasonCode | None], object] | None = None
        self.function_source_hash = hashlib.sha256(
            dedent("\n".join(self.source.splitlines()[start - 1 : end])).encode()
        ).hexdigest()
        self.current: MutationSnapshot | None = None
        self.error_seen = False
        self.seconds = 0.0
        self.cache_hits = 0
        self.early_reason: ReasonCode | None = None
        self.timeout = float(settings.mutant_timeout_floor_s)
        self.setup_seconds = time.monotonic() - self.started
        self.selected_test_ids: tuple[str, ...] = ()

    def sanity(self, tests: tuple[str, ...]) -> set[int]:
        """Stability, identical canary and error canary are never supplied by the cache."""
        runs = [
            self.execution.run(list(tests), self.settings.test_timeout_s)
            for _ in range(self.settings.validity_reruns)
        ]
        if any(
            r.returncode or r.timed_out or not r.protected_unchanged or r.writes_blocked
            for r in runs
        ):
            raise RuntimeError("ERROR_FLAKY_BASELINE")
        self.timeout = max(
            self.settings.mutant_timeout_floor_s,
            self.settings.mutant_timeout_multiplier
            * statistics.median(r.wall_seconds for r in runs),
        )
        for name, error, expected in [
            ("identical", False, "SURVIVED"),
            ("first-line-error", True, "KILLED"),
        ]:
            if error:
                import ast

                node = next(
                    n
                    for n in ast.walk(ast.parse(self.source))
                    if isinstance(n, ast.FunctionDef) and n.lineno == self.start
                )
                lines = self.source.splitlines(keepends=True)
                first = node.body[0].lineno - 1
                indent = lines[first][: len(lines[first]) - len(lines[first].lstrip())]
                self.sandbox.write(
                    "/work/repo/" + self.file,
                    "".join(
                        lines[:first]
                        + [indent + "raise RuntimeError('TESTFORGE_CANARY')\n"]
                        + lines[first:]
                    ),
                )
            try:
                protected_before = self.execution.files()
                raw = self.sandbox.execute(
                    ["python", "/opt/testforge/wrapper.py", *tests], self.timeout
                )
                actual, _ = canary_normalize(
                    raw.output, raw.timed_out, raw.native_status, self.file
                )
                if self.observe:
                    self.observe(
                        "MUTATION_CANARY_CHECKED",
                        {
                            "name": name,
                            "expected": expected,
                            "actual": actual,
                            "execution": raw.model_dump(),
                        },
                        None if actual == expected else ReasonCode.ERROR_CANARY_FAILED,
                    )
                if self.execution.files() != protected_before:
                    raise RuntimeError("INVALID: canary changed copied source/tests")
                if actual != expected:
                    raise RuntimeError("ERROR_CANARY_FAILED: " + name)
            finally:
                self.sandbox.write("/work/repo/" + self.file, self.source)
        self.selected_test_ids = tuple(runs[-1].tests)
        return set(runs[-1].coverage.get("files", {}).get(self.file, {}).get("executed_lines", []))

    def record(
        self, mutant: Mutant, status: str, raw: Execution | None = None, retries: int = 0
    ) -> MutantResult:
        raw = raw or Execution(output="", timed_out=False, duration_s=0)
        _, code = normalize(raw.output, raw.timed_out, raw.native_status)
        killed_by = None
        for line in raw.output.splitlines():
            if line.startswith("TESTFORGE_REPORT="):
                killed_by = json.loads(line.split("=", 1)[1]).get("failed")
        return MutantResult(
            mutant=mutant,
            status=status,
            status_reason=execution_reason(raw, status, code),
            wrapper_exit=code,
            killed_by=killed_by,
            duration_s=raw.duration_s,
            backend=self.backend.name,
            backend_version=self.backend.version,
            native_status=raw.native_status,
            retries=retries,
            diff="\n".join(
                difflib.unified_diff(
                    self.source.splitlines(),
                    mutant.mutated.splitlines(),
                    fromfile="a/" + self.file,
                    tofile="b/" + self.file,
                    lineterm="",
                )
            ),
        )

    def evaluate(
        self,
        tests: tuple[str, ...],
        *,
        new_tests: tuple[str, ...] | None = None,
        final: bool = False,
        early: bool = True,
    ) -> MutationSnapshot:
        """Only survivors execute against new tests; final pass resolves pending evidence."""
        covered = self.sanity(tests)
        tests = self.selected_test_ids
        prior = {r.mutant.mutant_key: r for r in self.current.results} if self.current else {}
        rows = {
            m.mutant_key: self.record(
                m, "UNRUN" if set(range(m.start_line, m.end_line + 1)) & covered else "NOT_COVERED"
            )
            for m in self.mutants
        }
        file_hashes = self.execution.files()
        selected_hashes = {
            file_hashes[t.split("::")[0]] for t in tests if t.split("::")[0] in file_hashes
        }
        for m in self.mutants:
            old = prior.get(m.mutant_key)
            cached = self.matrix.lookup(self.compatibility, m.mutant_key, selected_hashes)
            if old and old.status in {"KILLED", "TIMEOUT"}:
                rows[m.mutant_key] = old
            elif cached and any(
                cached == test or ("::" not in test and cached.split("::")[0] == test)
                for test in tests
            ):
                row = self.record(m, "KILLED")
                row.killed_by = cached
                row.status_reason = "Compatible accepted-test kill matrix"
                rows[m.mutant_key] = row
                self.cache_hits += 1
        pending = [m for m in self.mutants if rows[m.mutant_key].status == "UNRUN"]
        execution_tests = new_tests or tests
        self.backend.prepare(pending, execution_tests, self.timeout)
        self.early_reason = None
        for mutant in pending:
            if (
                self.settings.max_mutation_seconds is not None
                and self.seconds >= self.settings.max_mutation_seconds
            ):
                break
            raw = None
            total = 0.0
            for _attempt in range(2):
                protected_before = self.execution.files()
                raw = self.backend.run(mutant, execution_tests, self.timeout)
                if self.execution.files() != protected_before:
                    raise RuntimeError("INVALID: copied source/tests changed during mutation")
                total += raw.duration_s
                self.seconds += raw.duration_s
                status, _ = normalize(raw.output, raw.timed_out, raw.native_status)
                if status not in {"TIMEOUT", "ERROR"}:
                    break
            assert raw is not None
            raw.duration_s = total
            row = self.record(mutant, status, raw, _attempt)
            rows[mutant.mutant_key] = row
            self.error_seen |= status == "ERROR"
            (self.sandbox.artifacts / f"result-{self.backend.sequence:04d}.json").write_text(
                json.dumps({"record": row.model_dump(), "execution": raw.model_dump()}, indent=2)
            )
            scorable = [r for r in rows.values() if r.status != "NOT_COVERED"]
            if not final and early:
                self.early_reason = early_stop(
                    len(scorable),
                    sum(r.status != "UNRUN" for r in scorable),
                    sum(r.status in {"KILLED", "TIMEOUT"} for r in scorable),
                    self.settings.tau,
                    self.error_seen,
                )
                if self.early_reason:
                    break
        snapshot = MutationSnapshot(
            operator_policy_hash=hashlib.sha256(
                Path(__file__).with_name("operators.py").read_bytes()
            ).hexdigest(),
            function_id=self.function_id,
            function_source_hash=self.function_source_hash,
            backend=self.backend.name,
            backend_version=self.backend.version,
            source_hash=self.source_hash,
            selected_tests=list(tests),
            selected_keys=[m.mutant_key for m in self.mutants],
            results=list(rows.values()),
            final_pass=final,
        )
        executed = [r for r in snapshot.results if r.status not in {"NOT_COVERED", "UNRUN"}]
        if (
            executed
            and sum(r.status == "ERROR" for r in executed) / len(executed)
            > self.settings.mutation_error_fraction
        ):
            raise RuntimeError("ESCALATE_ENVIRONMENT: mutation ERROR fraction")
        return snapshot

    def commit(self, snapshot: MutationSnapshot) -> None:
        """Persist kills only after gain acceptance, never for a rejected candidate."""
        hashes = self.execution.files()
        for row in snapshot.results:
            if row.status == "KILLED" and row.killed_by:
                file = row.killed_by.split("::")[0]
                if file in hashes:
                    self.matrix.record(
                        self.compatibility,
                        row.mutant.mutant_key,
                        hashes[file],
                        row.killed_by,
                        accepted=True,
                    )
        self.current = snapshot

    def close(self) -> None:
        self.matrix.close()
