"""Synthetic envelope replay only; this is not a recorded provider run."""

import json
from pathlib import Path

from testforge.core.migrations import read_event
from testforge.core.reasons import ReasonCode


def test_foundation_event_replay() -> None:
    events = [
        read_event(json.loads(line))
        for line in Path("tests/golden/foundation_events.jsonl").read_text().splitlines()
    ]
    assert len(events) == 2
    assert events[0].run_id == events[1].run_id
    assert events[1].reason_code == ReasonCode.REJECT_FLAKY
    assert events[1].counters.llm_calls == 0
