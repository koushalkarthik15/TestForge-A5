"""Minimal Day 0 provider boundary; no generated code is executed."""

import json
import math
import urllib.request
from dataclasses import dataclass
from typing import Any, Protocol

ENDPOINTS = {
    "groq": "https://api.groq.com/openai/v1/chat/completions",
    "gemini": "https://generativelanguage.googleapis.com/v1beta/openai/chat/completions",
}


@dataclass(frozen=True)
class Completion:
    """Record response content and measured or estimated token accounting."""

    content: str
    input_tokens: int
    output_tokens: int
    estimated: bool
    model: str


class PilotProvider(Protocol):
    """Permit Writer/Critic pilot calls through one replaceable boundary."""

    def complete(self, prompt: str) -> Completion: ...


def build_request(
    provider: str, key: str, model: str, prompt: str, temperature: float
) -> urllib.request.Request:
    """Build an authenticated JSON request without putting credentials in the body."""
    return urllib.request.Request(
        ENDPOINTS[provider],
        data=json.dumps(
            {
                "model": model,
                **(
                    {"reasoning_effort": "low"}
                    if (provider == "groq" and model.startswith("openai/gpt-oss-"))
                    or (provider == "gemini" and model.startswith("gemini-3"))
                    else {}
                ),
                "messages": [{"role": "user", "content": prompt}],
                "temperature": temperature,
                "max_tokens": 2048,
                "response_format": {"type": "json_object"},
            }
        ).encode(),
        headers={
            "Authorization": f"Bearer {key}",
            "Content-Type": "application/json",
            "User-Agent": "TestForge-Pilot/0.1",
        },
    )


def decode_response(data: dict[str, Any], prompt: str) -> Completion:
    """Prefer provider usage; identify character-based estimates explicitly."""
    content = data["choices"][0]["message"]["content"]
    if not isinstance(content, str):
        raise ValueError("Provider returned no text content")
    usage = data.get("usage") or {}
    estimated = not all(
        isinstance(usage.get(k), int) for k in ("prompt_tokens", "completion_tokens")
    )
    return Completion(
        content,
        math.ceil(len(prompt) / 4) if estimated else usage["prompt_tokens"],
        math.ceil(len(content) / 4) if estimated else usage["completion_tokens"],
        estimated,
        str(data.get("model", "unreported")),
    )


@dataclass(repr=False)
class HTTPPilotProvider:
    """Keep credentials private and restrict transport to fixed provider endpoints."""

    provider: str
    key: str
    model: str
    temperature: float

    def complete(self, prompt: str) -> Completion:
        """Perform one bounded request; pilot orchestration records every retry."""
        request = build_request(self.provider, self.key, self.model, prompt, self.temperature)
        with urllib.request.urlopen(request, timeout=45) as response:
            return decode_response(json.load(response), prompt)
