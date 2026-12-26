"""Backend-independent mutation contracts; native kill labels are audit evidence."""

import difflib
import hashlib
import json
import re
from pathlib import PurePosixPath
from typing import Literal, Protocol

from pydantic import Field

from testforge.core.base import Contract

Status = Literal[
    "KILLED", "SURVIVED", "TIMEOUT", "NOT_COVERED", "SUSPECTED_EQUIVALENT", "UNRUN", "ERROR"
]
GROUPS = ("comparison", "arithmetic", "boolean", "negation", "numeric", "return")
BACKEND_VERSIONS = {"cosmic-ray": "8.7.0", "mutmut": "3.8.1", "inhouse": "1.0.0"}


class Mutant(Contract):
    """One first-order native mutation with a stable TestForge identity."""

    mutant_key: str
    file: str
    native_operator: str
    occurrence: int
    start_line: int
    end_line: int
    group: str
    original: str
    mutated: str

    @classmethod
    def create(
        cls,
        file: str,
        operator: str,
        occurrence: int,
        start: int,
        end: int,
        group: str,
        original: str,
        mutated: str,
    ) -> "Mutant":
        before, after = original.splitlines(), mutated.splitlines()
        changes = [
            (i, j, k, last)
            for tag, i, j, k, last in difflib.SequenceMatcher(
                None, before, after, autojunk=False
            ).get_opcodes()
            if tag != "equal"
        ]
        snippets = [[i + 1, before[i:j], after[k:last]] for i, j, k, last in changes]
        key = hashlib.sha256(
            json.dumps([file, start, snippets], ensure_ascii=False).encode()
        ).hexdigest()
        return cls(
            mutant_key=key,
            file=file,
            native_operator=operator,
            occurrence=occurrence,
            start_line=start,
            end_line=end,
            group=group,
            original=original,
            mutated=mutated,
        )


class Execution(Contract):
    """Raw execution evidence, never a native mutation score."""

    output: str
    timed_out: bool
    duration_s: float = Field(ge=0)
    native_status: str = ""
    native_diff: str | None = None


class MutantResult(Contract):
    """Normalized persisted record; schema is independent of FunctionState."""

    schema_version: Literal[1] = 1
    mutant: Mutant
    status: Status
    status_reason: str
    wrapper_exit: int | None
    killed_by: str | None = None
    duration_s: float = Field(ge=0)
    backend: str
    backend_version: str
    diff: str
    native_status: str
    retries: int = 0


class MutationRunner(Protocol):
    """Backends only discover mutations and run exact work items."""

    name: str
    version: str
    file: str
    sequence: int

    def discover(
        self, file: str, *, line_range: tuple[int, int] | None = None
    ) -> list[dict[str, object]]: ...
    def prepare(self, mutants: list[Mutant], tests: tuple[str, ...], timeout_s: float) -> None: ...
    def run(self, mutant: Mutant, tests: tuple[str, ...], timeout_s: float) -> Execution: ...


def normalize(output: str, timed_out: bool, native_status: str) -> tuple[Status, int | None]:
    """Use host timeout or the final wrapper marker; missing evidence is ERROR."""
    if timed_out or (output.strip() == "timeout" and "killed" in native_status.lower()):
        return "TIMEOUT", None
    lines = output.rstrip().splitlines()
    match = re.fullmatch(r"TESTFORGE_PYTEST_EXIT=(\d+)", lines[-1]) if lines else None
    if match is None:
        return "ERROR", None
    exit_code = int(match[1])
    if exit_code == 0:
        return "SURVIVED", 0
    if exit_code == 1:
        return "KILLED", 1
    return "ERROR", exit_code


def canary_normalize(
    output: str, timed_out: bool, native_status: str, target_file: str
) -> tuple[Status, int | None]:
    """Treat only the injected exception from this file as a killed error canary."""
    result = normalize(output, timed_out, native_status)
    if result[0] != "ERROR" or timed_out:
        return result
    report_lines = [line for line in output.splitlines() if line.startswith("TESTFORGE_REPORT=")]
    if not report_lines:
        return result
    try:
        metadata = json.loads(report_lines[-1].split("=", 1)[1])
    except (ValueError, IndexError):
        return result
    errors = metadata.get("collection_errors") if isinstance(metadata, dict) else None
    if not isinstance(errors, list):
        return result
    expected_path = PurePosixPath("/work/repo") / target_file
    injected_error = any(
        isinstance(error, dict)
        and error.get("path") == str(expected_path)
        and error.get("message") == "RuntimeError: TESTFORGE_CANARY"
        for error in errors
    )
    return ("KILLED", 1) if injected_error else result


def execution_reason(raw: Execution, status: str, wrapper_exit: int | None) -> str:
    """Explain observed failures without changing normalized outcomes or policy."""
    base = f"wrapper_exit={wrapper_exit}; native={raw.native_status}"
    if status != "ERROR":
        return base
    reports = [line for line in raw.output.splitlines() if line.startswith("TESTFORGE_REPORT=")]
    if not reports:
        return base
    try:
        metadata = json.loads(reports[-1].split("=", 1)[1])
    except ValueError:
        return base
    if not isinstance(metadata, dict):
        return base
    errors = metadata.get("collection_errors")
    if not isinstance(errors, list) or not errors or not isinstance(errors[0], dict):
        return base
    message = str(errors[0].get("message", "Collection diagnostic unavailable"))
    policy = metadata.get("warning_policy")
    policy = policy if isinstance(policy, dict) else {}
    config_file = policy.get("config_file")
    source = PurePosixPath(config_file) if isinstance(config_file, str) and config_file else None
    literal_warning = (
        "SyntaxError" in message
        and "literal" in message
        and bool(re.search(r"[\"']is(?: not)?[\"']", message))
    )
    repository_rule = (
        source is not None
        and not source.is_absolute()
        and ".." not in source.parts
        and policy.get("repository_filters") == ["error"]
        and not policy.get("command_line_filters")
        and not policy.get("interpreter_filters")
    )
    if literal_warning and repository_rule:
        reason = (
            "Repository warning policy promoted SyntaxWarning to an error during collection. "
            f"Rule source {config_file}, filterwarnings = error."
        )
    else:
        reason = "Collection failed. Warning-promotion provenance unavailable for this diagnostic."
    return reason + "\nDiagnostic " + message + "\n" + base
