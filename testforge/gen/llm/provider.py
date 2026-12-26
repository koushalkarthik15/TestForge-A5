"""Typed provider boundary for approved generation and stored-summary operations."""

import hashlib
import json
import math
import os
import threading
import time
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any, Literal, Protocol

from pydantic import Field

from testforge.core.base import Contract
from testforge.core.config import Settings
from testforge.gen.llm.pilot_provider import ENDPOINTS
from testforge.gen.redaction import redact


def digest(value: Any) -> str:
    """SHA-256 canonical JSON; never use process-randomized hashes for replay identity."""
    return hashlib.sha256(
        json.dumps(value, sort_keys=True, separators=(",", ":")).encode()
    ).hexdigest()


class LLMRequest(Contract):
    """Credential-free request identity including all model-visible inputs."""

    provider: Literal["groq", "gemini"]
    model: str
    role: Literal["writer", "critic", "summarizer"]
    messages: list[dict[str, str]]
    parameters: dict[str, Any] = Field(default_factory=dict)
    sample_index: int = Field(default=0, ge=0)

    @property
    def cache_key(self) -> str:
        return digest(self.model_dump())


class LLMResponse(Contract):
    """Provider token measurement is distinct from actual replay network activity."""

    content: str
    model: str
    input_tokens: int = Field(ge=0)
    output_tokens: int = Field(ge=0)
    estimated: bool = False
    latency_seconds: float = Field(default=0, ge=0)
    finish_reason: str | None = None
    model_version: str | None = None
    cache_hit: bool = False
    network_calls: int = Field(default=1, ge=0)
    transport_attempts: list[dict[str, Any]] = Field(default_factory=list)


class ProviderError(ValueError):
    """Redacted failure evidence, including every request attempted."""

    def __init__(
        self,
        message: str,
        attempts: list[dict[str, Any]],
        *,
        network_calls: int | None = None,
        cache_hit: bool = False,
    ):
        super().__init__(message)
        self.attempts = attempts
        self.cache_hit = cache_hit
        self.network_calls = len(attempts) if network_calls is None else network_calls


class BudgetExceeded(ProviderError):
    """A request refused before network activity, with replayable stop evidence."""

    def __init__(
        self,
        details: dict[str, Any],
        attempts: list[dict[str, Any]],
        *,
        network_calls: int | None = None,
        cache_hit: bool = False,
    ):
        self.details = details
        call_limit = details["call_limit"] if details["call_limit"] is not None else "unlimited"
        token_limit = details["token_limit"] if details["token_limit"] is not None else "unlimited"
        message = (
            f"Budget stop before the next {details['role']} request. "
            f"Call attempts charged {details['calls']}/{call_limit}. "
            f"Tokens charged {details['tokens']}/{token_limit}. "
            f"next request allowance {details['reservation']} tokens "
            f"({details['input_allowance']} conservative input + "
            f"{details['max_output']} maximum output). Limiting setting {details['setting']}. "
            "Unknown usage on failed attempts retains its conservative allowance."
        )
        super().__init__(message, attempts, network_calls=network_calls, cache_hit=cache_hit)


class LLMProvider(Protocol):
    def complete(self, request: LLMRequest) -> LLMResponse: ...


def load_credentials(path: Path = Path(".env")) -> dict[str, str]:
    """Read only host credential config; never include it in target context or reprs."""
    names = ("GROQ_API_KEY", "GEMINI_API_KEY")
    result = {name: os.environ.get(name, "") for name in names}
    if path.exists():
        for line in path.read_text().splitlines():
            if "=" in line and not line.lstrip().startswith("#"):
                name, value = line.split("=", 1)
                if name.strip() in result and not result[name.strip()]:
                    result[name.strip()] = value.strip().strip("\"'")
    return result


class HTTPProvider:
    """Fixed-endpoint, bounded transport; credentials never enter serialized models."""

    def __init__(self, settings: Settings, credentials: dict[str, str]):
        self.settings = settings
        self._credentials = credentials
        self._budget_calls = 0
        self._budget_tokens = 0
        self._budget_lock = threading.Lock()

    def _reserve(
        self, request: LLMRequest, attempts: list[dict[str, Any]], input_allowance: int
    ) -> int:
        if request.role == "summarizer":
            return 0  # The approved stored-summary operation owns its separate allowance.
        maximum = request.parameters.get("max_tokens", self.settings.llm_max_output_tokens)
        if type(maximum) is not int or maximum < 1:
            raise ProviderError("max_tokens must be a positive integer", attempts)
        reservation = input_allowance + maximum
        with self._budget_lock:
            setting = None
            if (
                self.settings.max_llm_calls is not None
                and self._budget_calls >= self.settings.max_llm_calls
            ):
                setting = "max_llm_calls"
            elif (
                self.settings.max_total_tokens is not None
                and self._budget_tokens + reservation > self.settings.max_total_tokens
            ):
                setting = "max_total_tokens"
            if setting:
                raise BudgetExceeded(
                    {
                        "role": request.role,
                        "setting": setting,
                        "calls": self._budget_calls,
                        "call_limit": self.settings.max_llm_calls,
                        "tokens": self._budget_tokens,
                        "token_limit": self.settings.max_total_tokens,
                        "reservation": reservation,
                        "input_allowance": input_allowance,
                        "max_output": maximum,
                        "estimated": True,
                    },
                    attempts,
                )
            self._budget_calls += 1
            self._budget_tokens += reservation
        return reservation

    def _settle(self, reservation: int, response: LLMResponse) -> None:
        if reservation:
            measured = response.input_tokens + response.output_tokens
            charge = max(reservation, measured) if response.estimated else measured
            with self._budget_lock:
                self._budget_tokens += charge - reservation

    def complete(self, request: LLMRequest) -> LLMResponse:
        name = "GROQ_API_KEY" if request.provider == "groq" else "GEMINI_API_KEY"
        key = self._credentials.get(name, "")
        if not key:
            raise ProviderError("Configured provider credential is missing", [])
        secrets = list(self._credentials.values())
        # Reject credential leaks rather than silently changing a request identity.
        if any(secret and secret in json.dumps(request.model_dump()) for secret in secrets):
            raise ProviderError("Request contains a configured credential", [])
        payload = {
            "model": request.model,
            "messages": request.messages,
            "response_format": {"type": "json_object"},
            "max_tokens": self.settings.llm_max_output_tokens,
            **request.parameters,
        }
        payload_bytes = json.dumps(payload).encode()
        attempts: list[dict[str, Any]] = []
        for retry in range(self.settings.llm_transport_retries + 1):
            started = time.perf_counter()
            req = urllib.request.Request(
                ENDPOINTS[request.provider],
                data=payload_bytes,
                headers={
                    "Authorization": f"Bearer {key}",
                    "Content-Type": "application/json",
                    "User-Agent": "TestForge/0.1",
                },
            )
            # Wire bytes include the model, messages and request framing. This is a
            # conservative input estimate, not an exact provider token count.
            reservation = self._reserve(request, attempts, len(payload_bytes))
            again = False
            try:
                with urllib.request.urlopen(req, timeout=self.settings.llm_timeout_s) as response:
                    data = json.load(response)
                item = data["choices"][0]
                content = item["message"]["content"]
                if not isinstance(content, str):
                    raise ValueError("Provider returned no text")
                usage = data.get("usage") or {}
                estimated = not all(
                    type(usage.get(n)) is int for n in ("prompt_tokens", "completion_tokens")
                )
                attempts.append(
                    {
                        "retry": retry,
                        "status": 200,
                        "latency_seconds": time.perf_counter() - started,
                    }
                )
                prompt = json.dumps(request.messages)
                result = LLMResponse(
                    content=redact(content, secrets),
                    model=data.get("model", request.model),
                    model_version=data.get("system_fingerprint"),
                    finish_reason=item.get("finish_reason"),
                    input_tokens=math.ceil(len(prompt) / 4)
                    if type(usage.get("prompt_tokens")) is not int
                    else usage["prompt_tokens"],
                    output_tokens=math.ceil(len(content) / 4)
                    if type(usage.get("completion_tokens")) is not int
                    else usage["completion_tokens"],
                    estimated=estimated,
                    latency_seconds=sum(a["latency_seconds"] for a in attempts),
                    network_calls=len(attempts),
                    transport_attempts=attempts,
                )
                self._settle(reservation, result)
                return result
            except urllib.error.HTTPError as error:
                attempts.append(
                    {
                        "retry": retry,
                        "status": error.code,
                        "error": redact(error.read().decode(errors="replace"), secrets),
                        "latency_seconds": time.perf_counter() - started,
                    }
                )
                again = error.code in (429, 500, 502, 503, 504)
            except (OSError, ValueError, KeyError, IndexError) as error:
                attempts.append(
                    {
                        "retry": retry,
                        "error_type": type(error).__name__,
                        "latency_seconds": time.perf_counter() - started,
                    }
                )
            if not again or retry == self.settings.llm_transport_retries:
                raise ProviderError("Provider request failed; see redacted attempts", attempts)
            time.sleep(
                min(self.settings.llm_backoff_cap_s, self.settings.llm_backoff_base_s * 2**retry)
            )
        raise AssertionError("Unreachable transport state")
