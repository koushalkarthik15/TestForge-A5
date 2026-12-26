import io
import json
import urllib.error
from unittest.mock import patch

from testforge.core.config import load_settings
from testforge.gen.contracts import CriticResponse
from testforge.gen.llm.provider import HTTPProvider, LLMRequest
from testforge.gen.writer import invoke_json


def test_429_retry_backoff_and_usage_are_accounted_for() -> None:
    error = urllib.error.HTTPError("https://fixed", 429, "limited", {}, io.BytesIO(b"quota"))
    body = {
        "model": "reported-model",
        "choices": [{"message": {"content": "{}"}, "finish_reason": "stop"}],
        "usage": {"prompt_tokens": 12, "completion_tokens": 5},
    }
    response = io.BytesIO(json.dumps(body).encode())
    provider = HTTPProvider(load_settings(), {"GROQ_API_KEY": "configured-key"})
    request = LLMRequest(provider="groq", model="m", role="writer", messages=[])
    with (
        patch("urllib.request.urlopen", side_effect=[error, response]),
        patch("time.sleep") as sleep,
    ):
        result = provider.complete(request)
    assert result.network_calls == 2
    assert result.input_tokens == 12 and not result.estimated
    assert result.transport_attempts[0]["status"] == 429
    sleep.assert_called_once_with(load_settings().llm_backoff_base_s)


def test_json_retry_keeps_messages_and_counts_both_responses() -> None:
    from testforge.gen.llm.provider import LLMResponse

    class JsonRetry:
        def __init__(self) -> None:
            self.requests: list[LLMRequest] = []

        def complete(self, request: LLMRequest) -> LLMResponse:
            self.requests.append(request)
            content = (
                "not JSON"
                if len(self.requests) == 1
                else json.dumps(
                    {
                        "diagnosis": "other",
                        "evidence": [],
                        "fix_instruction": "check setup",
                        "suspects_source_bug": False,
                    }
                )
            )
            return LLMResponse(content=content, model="m", input_tokens=1, output_tokens=2)

    provider = JsonRetry()
    records = []
    invoke_json(
        CriticResponse,
        "critic",
        "prompt",
        provider,
        load_settings(),
        "m",
        "groq",
        0,
        records.append,
    )
    assert len(records) == 2 and not records[0].json_valid and records[1].json_valid
    assert provider.requests[0].messages == provider.requests[1].messages
    assert provider.requests[0].cache_key != provider.requests[1].cache_key


def test_partial_usage_keeps_known_provider_count_and_estimates_only_missing_count() -> None:
    body = {
        "model": "m",
        "choices": [{"message": {"content": "{}"}}],
        "usage": {"prompt_tokens": 12},
    }
    response = io.BytesIO(json.dumps(body).encode())
    request = LLMRequest(provider="groq", model="m", role="writer", messages=[])
    with patch("urllib.request.urlopen", return_value=response):
        result = HTTPProvider(load_settings(), {"GROQ_API_KEY": "configured-key"}).complete(request)
    assert result.input_tokens == 12
    assert result.output_tokens == 1
    assert result.estimated
