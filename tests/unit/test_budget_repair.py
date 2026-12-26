"""Provider budget and CLI regression cases derived from the slugify trial."""

import io
import json
from unittest.mock import patch

import pytest

from testforge.cli.progress import result_lines
from testforge.core.config import load_settings
from testforge.gen.llm.provider import BudgetExceeded, HTTPProvider, LLMRequest


def response(tokens=5):
    return io.BytesIO(
        json.dumps(
            {
                "choices": [{"message": {"content": "{}"}}],
                "usage": {"prompt_tokens": tokens, "completion_tokens": 2},
            }
        ).encode()
    )


def request():
    return LLMRequest(
        provider="groq",
        model="fixture",
        role="writer",
        messages=[{"role": "user", "content": "boundary test"}],
        parameters={"max_tokens": 32},
    )


def test_budget_refuses_before_network():
    provider = HTTPProvider(
        load_settings().model_copy(update={"max_total_tokens": 1}), {"GROQ_API_KEY": "fixture-key"}
    )
    with patch("urllib.request.urlopen") as network:
        with pytest.raises(BudgetExceeded) as caught:
            provider.complete(request())
    network.assert_not_called()
    assert caught.value.network_calls == 0
    assert "before" in str(caught.value)


def test_budget_is_shared_across_calls():
    settings = load_settings().model_copy(update={"max_llm_calls": 1, "max_total_tokens": 10000})
    provider = HTTPProvider(settings, {"GROQ_API_KEY": "fixture-key"})
    with patch("urllib.request.urlopen", return_value=response()) as network:
        provider.complete(request())
        with pytest.raises(BudgetExceeded):
            provider.complete(request())
    assert network.call_count == 1


def test_old_token_overrun_is_reported_and_limit_is_actionable():
    report = {
        "status": "completed",
        "network_calls": 7,
        "effective_config": {"max_total_tokens": 12000, "max_llm_calls": 12},
        "counters": {"input_tokens": 11118, "output_tokens": 2818, "llm_calls": 7},
        "functions": [
            {
                "function_id": "tools/check_dist.py::check_metadata",
                "status": "DONE_PARTIAL",
                "reason_code": "SKIP_BUDGET",
                "accepted_tests": [],
            }
        ],
    }
    text = "\n".join(result_lines(report, 85))
    for value in ["13,936", "12,000", "11,118", "2,818", "max_total_tokens", "fresh"]:
        assert value in text
    assert "exceeded" in text.lower()


def test_transport_retry_cannot_exceed_call_cap():
    import urllib.error

    provider = HTTPProvider(
        load_settings().model_copy(update={"max_llm_calls": 1}), {"GROQ_API_KEY": "fixture-key"}
    )
    limited = urllib.error.HTTPError("https://fixed", 429, "limited", {}, io.BytesIO(b"quota"))
    with patch("urllib.request.urlopen", side_effect=limited) as network, patch("time.sleep"):
        with pytest.raises(BudgetExceeded) as caught:
            provider.complete(request())
    assert network.call_count == 1
    assert caught.value.network_calls == 1
    assert len(caught.value.attempts) == 1


def test_measured_usage_reconciles_reservation():
    provider = HTTPProvider(
        load_settings().model_copy(update={"max_total_tokens": 300}),
        {"GROQ_API_KEY": "fixture-key"},
    )
    with patch("urllib.request.urlopen", side_effect=[response(), response()]) as network:
        provider.complete(request())
        provider.complete(request())
    assert network.call_count == 2


def test_budget_refusal_records_and_replays_without_network(tmp_path):
    from testforge.gen.llm.replay import RecordingProvider, ReplayProvider

    provider = HTTPProvider(
        load_settings().model_copy(update={"max_total_tokens": 1}), {"GROQ_API_KEY": "fixture-key"}
    )
    with pytest.raises(BudgetExceeded) as original:
        RecordingProvider(provider, tmp_path, provenance="constructed-budget-test").complete(
            request()
        )
    with patch("urllib.request.urlopen", side_effect=AssertionError("No replay network")):
        with pytest.raises(BudgetExceeded) as replayed:
            ReplayProvider(tmp_path).complete(request())
    assert replayed.value.details == original.value.details
    assert replayed.value.cache_hit and replayed.value.network_calls == 0


def test_json_retry_obeys_shared_budget():
    from testforge.gen.contracts import CriticResponse
    from testforge.gen.writer import invoke_json

    provider = HTTPProvider(
        load_settings().model_copy(update={"max_llm_calls": 1}), {"GROQ_API_KEY": "fixture-key"}
    )
    calls = []
    with patch("urllib.request.urlopen", return_value=response()) as network:
        with pytest.raises(BudgetExceeded):
            invoke_json(
                CriticResponse,
                "critic",
                "prompt",
                provider,
                load_settings(),
                "fixture",
                "groq",
                0,
                calls.append,
            )
    assert network.call_count == 1
    assert len(calls) == 2
    assert calls[1].network_calls == 0
    assert calls[1].error.startswith("Budget stop")


def test_cli_unknown_usage_does_not_become_zero():
    report = {
        "status": "completed",
        "network_calls": 0,
        "functions": [{"function_id": "f", "status": "DONE_PARTIAL", "reason_code": "SKIP_BUDGET"}],
    }
    text = "\n".join(result_lines(report, 1))
    assert "Total recorded tokens unavailable / unavailable" in text


def test_estimated_usage_keeps_conservative_charge():
    provider = HTTPProvider(
        load_settings().model_copy(update={"max_total_tokens": 300}),
        {"GROQ_API_KEY": "fixture-key"},
    )
    body = io.BytesIO(json.dumps({"choices": [{"message": {"content": "{}"}}]}).encode())
    with patch("urllib.request.urlopen", return_value=body) as network:
        result = provider.complete(request())
        with pytest.raises(BudgetExceeded):
            provider.complete(request())
    assert result.estimated
    assert network.call_count == 1


def test_retry_refusal_replay_keeps_actual_attempt_history(tmp_path):
    import urllib.error

    from testforge.gen.llm.replay import RecordingProvider, ReplayProvider

    provider = HTTPProvider(
        load_settings().model_copy(update={"max_llm_calls": 1}), {"GROQ_API_KEY": "fixture-key"}
    )
    limited = urllib.error.HTTPError("https://fixed", 429, "limited", {}, io.BytesIO(b"quota"))
    with patch("urllib.request.urlopen", side_effect=limited), patch("time.sleep"):
        with pytest.raises(BudgetExceeded) as recorded:
            RecordingProvider(provider, tmp_path, provenance="constructed-budget-test").complete(
                request()
            )
    with patch("urllib.request.urlopen", side_effect=AssertionError("No replay network")):
        with pytest.raises(BudgetExceeded) as replayed:
            ReplayProvider(tmp_path).complete(request())
    assert recorded.value.network_calls == 1
    assert replayed.value.network_calls == 0
    assert len(replayed.value.attempts) == 1


def test_reported_overage_stops_subsequent_requests():
    provider = HTTPProvider(
        load_settings().model_copy(update={"max_total_tokens": 1000}),
        {"GROQ_API_KEY": "fixture-key"},
    )
    with patch("urllib.request.urlopen", return_value=response(1500)) as network:
        result = provider.complete(request())
        with pytest.raises(BudgetExceeded) as caught:
            provider.complete(request())
    assert result.input_tokens == 1500
    assert caught.value.details["tokens"] == 1502
    assert network.call_count == 1
