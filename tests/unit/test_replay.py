import json
from pathlib import Path

import pytest

from testforge.gen.llm.provider import LLMRequest, LLMResponse
from testforge.gen.llm.replay import RecordingProvider, ReplayProvider


class Fake:
    """Constructed provider only, not real network evidence."""

    def __init__(self) -> None:
        self.calls = 0

    def complete(self, request: LLMRequest) -> LLMResponse:
        self.calls += 1
        return LLMResponse(content="{}", model=request.model, input_tokens=3, output_tokens=2)


def test_record_replay_is_offline_and_detects_corruption(tmp_path: Path) -> None:
    request = LLMRequest(
        provider="groq",
        model="model",
        role="writer",
        messages=[{"role": "user", "content": "context"}],
    )
    fake = Fake()
    record = RecordingProvider(fake, tmp_path, provenance="constructed-test")
    response = record.complete(request)
    replay = ReplayProvider(tmp_path)
    restored = replay.complete(request)
    assert fake.calls == 1
    assert restored.content == response.content
    assert restored.cache_hit and restored.network_calls == 0
    path = tmp_path / f"{request.cache_key}.json"
    data = json.loads(path.read_text())
    data["response"]["content"] = "changed"
    path.write_text(json.dumps(data))
    with pytest.raises(ValueError, match="integrity"):
        replay.complete(request)


def test_replay_miss_never_calls_provider(tmp_path: Path) -> None:
    request = LLMRequest(provider="groq", model="m", role="critic", messages=[])
    with pytest.raises(FileNotFoundError, match="Replay cache miss"):
        ReplayProvider(tmp_path).complete(request)


def test_recorded_provider_failure_replays_without_live_activity(tmp_path: Path) -> None:
    from testforge.gen.llm.provider import ProviderError

    class Failed:
        def complete(self, request: LLMRequest) -> LLMResponse:
            raise ProviderError("rate limited", [{"status": 429, "retry": 0}])

    request = LLMRequest(provider="groq", model="m", role="writer", messages=[])
    with pytest.raises(ProviderError):
        RecordingProvider(Failed(), tmp_path, provenance="constructed-test").complete(request)
    with pytest.raises(ProviderError) as failure:
        ReplayProvider(tmp_path).complete(request)
    assert failure.value.network_calls == 0
    assert failure.value.attempts[0]["status"] == 429


def test_paired_live_recording_reuses_verified_request_without_duplicate_call(
    tmp_path: Path,
) -> None:
    from testforge.gen.llm.provider import LLMResponse
    from testforge.gen.llm.replay import PairedRecordingProvider

    class CountedProvider:
        calls = 0

        def complete(self, request):
            self.calls += 1
            return LLMResponse(
                content="{}", model=request.model, input_tokens=2, output_tokens=1, network_calls=1
            )

    underlying = CountedProvider()
    paired = PairedRecordingProvider(underlying, tmp_path, provenance="real-provider")
    request = LLMRequest(
        provider="groq",
        model="m",
        role="writer",
        messages=[{"role": "user", "content": "paired"}],
        parameters={},
        sample_index=0,
    )
    first = paired.complete(request)
    second = paired.complete(request)
    assert underlying.calls == 1
    assert first.network_calls == 1 and second.network_calls == 0 and second.cache_hit
    assert paired.provenances == {"real-provider"}
