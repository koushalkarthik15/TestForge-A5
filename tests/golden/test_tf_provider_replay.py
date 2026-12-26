"""Actual Day 3 Writer response replay; full native execution is tested separately."""

import json
from pathlib import Path

from testforge.gen.contracts import WriterResponse
from testforge.gen.llm.provider import LLMRequest
from testforge.gen.llm.replay import ReplayProvider


def test_real_tf_writer_recording_replays_without_network() -> None:
    root = Path(__file__).parent / "day3_provider_recordings"
    records = list(root.glob("*.json"))
    assert len(records) == 1
    record = json.loads(records[0].read_text())
    assert record["provenance"] == "real-provider"
    request = LLMRequest.model_validate(record["request"])
    assert request.role == "writer"
    response = ReplayProvider(root).complete(request)
    assert response.cache_hit and response.network_calls == 0
    output = WriterResponse.model_validate_json(response.content)
    assert output.test_code and output.assertions
