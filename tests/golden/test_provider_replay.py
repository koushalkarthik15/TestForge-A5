"""Actual Day 2 provider recording; response replay only, not full pipeline evaluation."""

import json
from pathlib import Path
from unittest.mock import patch

from testforge.gen.contracts import WriterResponse
from testforge.gen.llm.provider import LLMRequest
from testforge.gen.llm.replay import ReplayProvider


def test_real_writer_recording_replays_without_network() -> None:
    directory = Path(__file__).with_name("provider_recordings")
    paths = list(directory.glob("*.json"))
    assert len(paths) == 1
    recorded = json.loads(paths[0].read_text())
    assert recorded["provenance"] == "real-provider"
    request = LLMRequest.model_validate(recorded["request"])
    with patch("urllib.request.urlopen", side_effect=AssertionError("Network forbidden in replay")):
        response = ReplayProvider(directory).complete(request)
    assert response.cache_hit and response.network_calls == 0
    assert (response.input_tokens, response.output_tokens) == (587, 394)
    assert WriterResponse.model_validate_json(response.content).test_code
