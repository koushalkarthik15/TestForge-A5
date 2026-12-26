"""Low-frequency, read-only terminal observation of existing pipeline events."""

import json
import shutil
import sys
import threading
import time
from pathlib import Path
from types import TracebackType
from typing import Any, TextIO

from testforge.cli.stops import stop_lines
from testforge.mutation.models import MutationSnapshot

STAGES = {
    "RUN_STARTED": "Preparing isolated run",
    "PREFLIGHT_OK": "Baseline checks complete",
    "BASELINE_COMPLETED": "Measuring baseline",
    "RISK_COMPUTED": "Ranking functions",
    "TARGETS_SELECTED": "Functions selected",
    "ATTEMPT_STARTED": "Generating candidate tests",
    "LLM_CALL": "Processing model response",
    "SAFETY_CHECKED": "Checking safety",
    "TEST_EXECUTED": "Checking tests",
    "VALIDITY_CHECKED": "Checking validity",
    "FAILURE_CLASSIFIED": "Diagnosing failure",
    "CRITIC_DIAGNOSED": "Preparing repair",
    "MUTATION_CANARY_CHECKED": "Mutation verification",
    "MUTATION_COMPLETED": "Mutation verification complete",
    "GAIN_MEASURED": "Measuring test gain",
    "TEST_ACCEPTED": "Test accepted",
    "TEST_REJECTED": "Candidate rejected",
    "FUNCTION_FINISHED": "Function complete",
    "RUN_FINISHED": "Run finished",
}


def progress_line(
    stage: str, elapsed: float, completed: set[str], total: int | None, frame: int
) -> str:
    label = f"{'|/-\\'[frame % 4]} {stage} | {int(elapsed)}s"
    if total:
        count = min(len(completed), total)
        filled = count * 16 // total
        label += f" | [{'#' * filled}{'-' * (16 - filled)}] {count}/{total} functions"
    return label


class ProgressDisplay:
    """Observe logs in a daemon thread, without owning or altering execution."""

    def __init__(self, output: Path, total: int | None, stream: TextIO | None = None):
        self.output = output
        self.total = total
        self.stream = stream if stream is not None else sys.stderr
        self.completed: set[str] = set()
        self.stage = "Checking Docker and preparing baseline"
        self.started = time.monotonic()
        self.offsets: dict[Path, int] = {}
        self.stop = threading.Event()
        self.thread: threading.Thread | None = None
        self.last = ""
        self.frame = 0

    def update(self) -> None:
        for path in (self.output / "analysis/events.jsonl", self.output / "events.jsonl"):
            try:
                with path.open() as source:
                    offset = self.offsets.get(path, 0)
                    if path.stat().st_size < offset:
                        offset = 0
                    source.seek(offset)
                    while line := source.readline():
                        if not line.endswith("\n"):
                            break
                        self.offsets[path] = source.tell()
                        try:
                            event = json.loads(line)
                        except ValueError:
                            continue
                        if not isinstance(event, dict):
                            continue
                        name = event.get("event")
                        self.stage = STAGES.get(str(name), self.stage)
                        if name == "FUNCTION_FINISHED" and isinstance(
                            event.get("function_id"), str
                        ):
                            self.completed.add(event["function_id"])
            except (OSError, UnicodeError):
                continue
        elapsed = time.monotonic() - self.started
        if self.stream.isatty():
            line = progress_line(self.stage, elapsed, self.completed, self.total, self.frame)
            width = max(1, shutil.get_terminal_size().columns - 1)
            self.stream.write("\r\x1b[2K" + line[:width])
            self.stream.flush()
        elif self.stage != self.last:
            self.stream.write(f"{self.stage}\n")
            self.stream.flush()
        self.last = self.stage
        self.frame += 1

    def _observe(self) -> None:
        while not self.stop.wait(1):
            self.update()

    def __enter__(self) -> "ProgressDisplay":
        self.stream.write("Stages  Baseline > Rank > Generate > Check/repair > Mutate > Result\n")
        self.update()
        self.thread = threading.Thread(target=self._observe, daemon=True)
        self.thread.start()
        return self

    def __exit__(
        self,
        exc_type: type[BaseException] | None,
        exc: BaseException | None,
        traceback: TracebackType | None,
    ) -> None:
        self.stop.set()
        if self.thread:
            self.thread.join()
        self.update()
        if self.stream.isatty():
            self.stream.write("\n")
        if exc_type is not None:
            self.stream.write("Execution stopped. Existing evidence is retained.\n")


def mutation_error_lines(results: list[dict[str, Any]]) -> list[str]:
    """Display stored error provenance independently from scores and verdicts."""
    errors = [row for row in results if row.get("status") == "ERROR"]
    if not errors:
        return []
    pending = sum(row.get("status") == "UNRUN" for row in results)
    lines = [f"  Mutation errors {len(errors)}. Sampled outcomes {len(results)}, unrun {pending}."]
    reasons = []
    for row in errors:
        reason = row.get("status_reason")
        if isinstance(reason, str) and reason.startswith(
            ("Repository warning policy", "Collection failed")
        ):
            description = reason.splitlines()[0]
        else:
            description = "Detailed error provenance unavailable in this saved record."
        if description not in reasons:
            reasons.append(description)
    lines.extend("  " + reason for reason in reasons)
    return lines


def result_lines(
    report: dict[str, Any],
    elapsed: float,
    *,
    output: Path | None = None,
    config: Path | None = None,
) -> list[str]:
    """Format stored completion facts without creating a score or verdict."""
    lines = [
        "\nTESTFORGE RESULTS",
        f"Status {report['status']} | Elapsed {elapsed:.1f}s",
        f"Actual provider requests {report['network_calls']}",
    ]
    selection = report.get("selection")
    if isinstance(selection, dict):
        scope = selection["scope"]
        lines.append(
            f"Selection {selection['mode']} | Scope {', '.join(scope['roots'])} ({scope['basis']})"
        )
    for state in report.get("functions", []):
        lines.append(f"{state['function_id']}: {state['status']} ({state['reason_code']})")
        accepted = state.get("accepted_tests")
        count = str(len(accepted)) if isinstance(accepted, list) else "unavailable — not recorded"
        lines.append(f"  Accepted tests {count}")
        mutation = state.get("mutation_current")
        if isinstance(mutation, dict):
            snapshot = MutationSnapshot.model_validate(mutation)
            scores = snapshot.scores()
            if scores.raw is not None:
                raw = f"{scores.raw:.1%}"
            elif not snapshot.selected_keys:
                raw = "unavailable — no eligible mutants after filtering"
            elif scores.counts.get("UNRUN", 0):
                raw = "unavailable — sampled mutants remain unrun"
            else:
                raw = "unavailable — zero killed/surviving scoring denominator"
            lines.append(f"  Mutation raw score {raw}")
            lines.extend(mutation_error_lines(mutation.get("results", [])))
        else:
            lines.append("  Mutation unavailable — no current measurement recorded")
    lines.extend(stop_lines(report, output, config))
    return lines
