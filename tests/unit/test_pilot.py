import pytest
from pydantic import ValidationError

from scripts.run_llm_pilot import CriticResponse, WriterResponse, make_prompts, redact


def test_pilot_uses_only_constructed_writer_and_critic_prompts() -> None:
    prompts = make_prompts()
    assert len(prompts) == 10
    assert sum(prompt["role"] == "writer" for prompt in prompts) == 5
    assert sum(prompt["role"] == "critic" for prompt in prompts) == 5
    assert all("def " in prompt["prompt"] for prompt in prompts)


def test_pilot_rejects_invalid_model_output() -> None:
    with pytest.raises(ValidationError):
        WriterResponse.model_validate({"test_code": "pass", "assertions": "wrong type"})
    with pytest.raises(ValidationError):
        CriticResponse.model_validate(
            {
                "diagnosis": "invented",
                "evidence": [],
                "fix_instruction": "fix",
                "suspects_source_bug": False,
            }
        )


def test_pilot_redacts_every_configured_credential() -> None:
    assert redact("failed: abc-token xyz-token", ["abc-token", "xyz-token"]) == (
        "failed: [REDACTED] [REDACTED]"
    )


def test_live_pilot_critic_context_contains_observed_failures() -> None:
    from scripts.run_llm_pilot import make_observed_prompts

    prompts = make_observed_prompts()
    critics = [prompt for prompt in prompts if prompt["role"] == "critic"]
    assert len(critics) == 5
    assert all("AssertionError" in prompt["prompt"] for prompt in critics)
    assert all("ASSERTION_MISMATCH" in prompt["prompt"] for prompt in critics)
