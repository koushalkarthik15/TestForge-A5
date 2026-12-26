"""Seven end-of-run invariants derived from actual persisted run evidence."""

import hashlib
import json
import re
from collections.abc import Sequence
from pathlib import Path
from typing import Any

from testforge.core.config import Settings
from testforge.core.models import FunctionState, FunctionStatus


def check_invariants(
    states: Sequence[FunctionState],
    selected: list[str],
    unchanged: bool,
    settings: Settings,
    events: list[dict[str, Any]],
    artifacts: Path | None = None,
) -> dict[str, bool]:
    """Unselected index entries are not processing states; budget overrun is one step only."""
    terminal = {
        FunctionStatus.DONE_TARGET_MET,
        FunctionStatus.DONE_PARTIAL,
        FunctionStatus.ESCALATED,
        FunctionStatus.SKIPPED,
    }
    snapshots = [s.mutation_current for s in states if s.mutation_current is not None]
    # A step started before a limit may finish. Every subsequent attempt/function
    # must have been suppressed by budget routing, verified from the event prefix.
    overrun_ok = True
    counters_by_function: dict[str, dict[str, Any]] = {}
    for e in events:
        calls = sum(c["llm_calls"] for c in counters_by_function.values())
        tokens = sum(c["input_tokens"] + c["output_tokens"] for c in counters_by_function.values())
        if e["event"] == "ATTEMPT_STARTED" and (
            (settings.max_llm_calls is not None and calls >= settings.max_llm_calls)
            or (settings.max_total_tokens is not None and tokens >= settings.max_total_tokens)
        ):
            overrun_ok = False
        if e.get("function_id"):
            counters_by_function[e["function_id"]] = e["counters"]

    valid_refs = {
        (e.get("function_id"), ref)
        for e in events
        if e["event"] == "VALIDITY_CHECKED"
        for ref in e.get("evidence", [])
    }
    accepted_valid = True
    for state in states:
        accepted_valid &= set(state.accepted_tests) == {
            a.generated_path for a in state.attempts if a.kept
        }
        for attempt in state.attempts:
            if not attempt.kept:
                continue
            reference = attempt.validity_artifact or ""
            if (
                not attempt.valid
                or artifacts is None
                or (state.function_id, reference) not in valid_refs
                or not re.fullmatch(r"artifact:[a-f0-9]{64}", reference)
            ):
                accepted_valid = False
                continue
            try:
                content = (artifacts / (reference.split(":")[1] + ".json")).read_bytes()
                record = json.loads(content)
                runs = record.get("executions", [])
                accepted_valid &= (
                    hashlib.sha256(content).hexdigest() == reference.split(":")[1]
                    and record.get("valid") is True
                    and record.get("collection_ok") is True
                    and len(runs) == settings.validity_reruns
                    and all(
                        run.get("returncode") == 0
                        and run.get("protected_unchanged") is True
                        and not run.get("timed_out")
                        and not run.get("writes_blocked")
                        and bool(run.get("tests"))
                        for run in runs
                    )
                )
            except (OSError, ValueError, TypeError, AttributeError):
                accepted_valid = False
    return {
        "1_original_hashes": unchanged,
        "2_selected_terminal": {s.function_id for s in states} == set(selected)
        and all(s.status in terminal for s in states),
        "3_accepted_valid": accepted_valid,
        "4_mutant_partition": all(
            len(x.selected_keys) == len(x.results)
            and len({r.mutant.mutant_key for r in x.results}) == len(x.results)
            for x in snapshots
        ),
        "5_budgets": overrun_ok,
        "6_routing_reasons": all(not e.get("decision") or e.get("reason_code") for e in events),
        "7_one_backend_version": len({(x.backend, x.backend_version) for x in snapshots}) <= 1,
    }
