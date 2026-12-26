"""End-of-run checks must reject invented validity and global budget overrun."""

from testforge.core.config import load_settings
from testforge.core.models import FunctionState
from testforge.graph.invariants import check_invariants
from testforge.graph.state import AttemptRecord


def test_kept_flag_without_three_run_evidence_is_not_validity() -> None:
    state = FunctionState(
        function_id="a.py::f",
        source_hash="a" * 64,
        status="DONE_PARTIAL",
        accepted_tests=["generated/test_f.py"],
        attempts=[
            AttemptRecord(
                attempt_id="a:1",
                number=1,
                generated_path="generated/test_f.py",
                valid=True,
                kept=True,
                validity_artifact="artifact:" + "b" * 64,
            )
        ],
    )
    assert not check_invariants([state], ["a.py::f"], True, load_settings(), [])["3_accepted_valid"]


def test_global_calls_accumulate_across_functions() -> None:
    settings = load_settings().model_copy(update={"max_llm_calls": 2})
    events = [
        dict(
            event="LLM_CALL",
            function_id=fn,
            counters=dict(llm_calls=1, input_tokens=0, output_tokens=0),
        )
        for fn in ["f", "g"]
    ]
    events.append(
        dict(
            event="ATTEMPT_STARTED",
            function_id="h",
            counters=dict(llm_calls=0, input_tokens=0, output_tokens=0),
        )
    )
    assert not check_invariants([], [], True, settings, events)["5_budgets"]
