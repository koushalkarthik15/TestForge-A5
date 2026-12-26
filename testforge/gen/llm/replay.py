"""Integrity-checked, credential-free record/replay; replay never falls back to live."""

import json
from pathlib import Path
from typing import Any

from testforge.gen.llm.provider import (
    BudgetExceeded,
    LLMProvider,
    LLMRequest,
    LLMResponse,
    ProviderError,
    digest,
)


class RecordingProvider:
    def __init__(self, provider: LLMProvider, directory: Path, *, provenance: str):
        self.provider, self.directory, self.provenance = provider, directory, provenance

    def complete(self, request: LLMRequest) -> LLMResponse:
        self.directory.mkdir(parents=True, exist_ok=True)
        path = self.directory / f"{request.cache_key}.json"
        if path.exists():
            raise FileExistsError(
                "Recording exists; use replay or a new sample_index/cache directory"
            )
        record: dict[str, Any] = {
            "schema_v": 1,
            "request": request.model_dump(),
            "provenance": self.provenance,
        }
        try:
            response = self.provider.complete(request)
            record["response"] = response.model_dump()
        except ProviderError as error:
            record["error"] = {
                "message": str(error),
                "attempts": error.attempts,
                "network_calls": error.network_calls,
            }
            if isinstance(error, BudgetExceeded):
                record["error"]["budget_stop"] = error.details
            record["integrity"] = digest(record)
            path.write_text(json.dumps(record, indent=2) + "\n")
            raise
        record["integrity"] = digest(record)
        path.write_text(json.dumps(record, indent=2) + "\n")
        return response


class ReplayProvider:
    def __init__(self, directory: Path):
        self.directory = directory
        self.provenances: set[str] = set()

    def complete(self, request: LLMRequest) -> LLMResponse:
        path = self.directory / f"{request.cache_key}.json"
        if not path.exists():
            raise FileNotFoundError(f"Replay cache miss: {request.cache_key}")
        record = json.loads(path.read_text())
        checksum = record.pop("integrity", None)
        if (
            checksum != digest(record)
            or record.get("schema_v") != 1
            or record.get("request") != request.model_dump()
        ):
            raise ValueError("Replay cache integrity or request mismatch")
        self.provenances.add(record.get("provenance") or "unknown")
        if "error" in record:
            data = record["error"]
            if "budget_stop" in data:
                raise BudgetExceeded(
                    data["budget_stop"], data["attempts"], network_calls=0, cache_hit=True
                )
            raise ProviderError(data["message"], data["attempts"], network_calls=0, cache_hit=True)
        response = LLMResponse.model_validate(record["response"])
        return response.model_copy(update={"cache_hit": True, "network_calls": 0})


class PairedRecordingProvider:
    """Explicit live-record evaluation: reuse exact paired prompts within a repeat.

    Replay mode never constructs this adapter. An existing corrupt/error record
    fails through the ordinary replay reader, without a new provider call.
    """

    def __init__(self, provider: LLMProvider, directory: Path, *, provenance: str):
        self.directory = directory
        self.recording = RecordingProvider(provider, directory, provenance=provenance)
        self.replay = ReplayProvider(directory)
        self.provenances: set[str] = set()

    def complete(self, request: LLMRequest) -> LLMResponse:
        if (self.directory / f"{request.cache_key}.json").exists():
            try:
                return self.replay.complete(request)
            finally:
                self.provenances.update(self.replay.provenances)
        self.provenances.add(self.recording.provenance)
        return self.recording.complete(request)


def bind_mutation_backend(provider: LLMProvider, backend: str) -> None:
    """Keep legacy Cosmic Ray recordings readable and optional caches explicit."""
    from testforge.mutation.backends import backend_version

    if not isinstance(provider, (ReplayProvider, RecordingProvider, PairedRecordingProvider)):
        return
    marker = provider.directory / "mutation-backend.binding"
    expected = {"backend": backend, "version": backend_version(backend)}
    if marker.exists():
        if json.loads(marker.read_text()) != expected:
            raise ValueError("Mutation backend recording does not match selected backend/version")
        return
    if backend == "cosmic-ray":
        return
    if isinstance(provider, ReplayProvider) or (
        provider.directory.exists() and any(provider.directory.iterdir())
    ):
        raise ValueError(
            "Missing compatible mutation backend recording; use a separate recording directory"
        )
    provider.directory.mkdir(parents=True, exist_ok=True)
    try:
        with marker.open("x") as stream:
            json.dump(expected, stream)
    except FileExistsError:
        if json.loads(marker.read_text()) != expected:
            raise ValueError("Mutation backend recording was claimed by another backend") from None
