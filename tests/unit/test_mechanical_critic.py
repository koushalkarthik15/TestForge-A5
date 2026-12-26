"""Approved mechanical fallback preserves the real category and requires its explicit gate."""

import json

import pytest

from testforge.core.config import load_settings
from testforge.core.reasons import ReasonCode
from testforge.exec.classifier import FailureEvidence
from testforge.gen.context import PromptContext
from testforge.gen.critic import diagnose
from testforge.gen.llm.provider import LLMResponse


def test_mechanical_critic_requires_exhausted_autofix_gate() -> None:
    class Provider:
        calls = 0

        def complete(self, request):
            self.calls += 1
            assert "SYNTAX_ERROR" in request.messages[0]["content"]
            return LLMResponse(
                model=request.model,
                content=json.dumps(
                    {
                        "diagnosis": "other",
                        "evidence": ["literal escaped newlines"],
                        "fix_instruction": "Return real newlines after JSON decode.",
                        "suspects_source_bug": False,
                    }
                ),
                input_tokens=0,
                output_tokens=0,
                network_calls=0,
            )

    provider = Provider()
    context = PromptContext(
        text="source",
        sha256="a" * 64,
        estimated_tokens=1,
        import_path="a.f",
        import_statement="from a import f",
    )
    failure = FailureEvidence(category="SYNTAX_ERROR", reason=ReasonCode.FAIL_SYNTAX)
    args = (
        provider,
        context,
        failure,
        r"from a import f\ndef test_f():",
        load_settings(),
        "fixture",
        "groq",
        0,
        lambda call: None,
    )
    with pytest.raises(ValueError):
        diagnose(*args)
    assert provider.calls == 0
    assert diagnose(*args, mechanical_after_autofix=True).diagnosis == "other"
    assert provider.calls == 1


def test_failure_prompt_redacts_credentials_before_provider_boundary(monkeypatch):
    from testforge.gen import critic

    prompts = []
    monkeypatch.setattr(critic, "invoke_json", lambda *args: prompts.append(args[2]))
    context = PromptContext(
        text="source",
        sha256="a" * 64,
        estimated_tokens=1,
        import_path="a.f",
        import_statement="from a import f",
    )
    failure = FailureEvidence(
        category="UNKNOWN",
        reason=ReasonCode.FAIL_UNKNOWN,
        message="observed credential-value",
        traceback="trace credential-value",
    )
    critic.diagnose(
        None,
        context,
        failure,
        "candidate credential-value",
        load_settings(),
        "fixture",
        "groq",
        0,
        lambda call: None,
        credentials=("credential-value",),
    )
    assert "credential-value" not in prompts[0]
    assert "[REDACTED]" in prompts[0]
    assert "UNKNOWN" in prompts[0]


def test_survivor_prompt_redacts_credentials_before_provider_boundary(monkeypatch):
    from types import SimpleNamespace

    from testforge.gen import critic

    prompts = []
    monkeypatch.setattr(critic, "invoke_json", lambda *args: prompts.append(args[2]))
    context = PromptContext(
        text="source",
        sha256="a" * 64,
        estimated_tokens=1,
        import_path="a.f",
        import_statement="from a import f",
    )
    survivor = SimpleNamespace(
        status="SURVIVED",
        diff="mutation credential-value",
        mutant=SimpleNamespace(group="return", start_line=3),
    )
    critic.diagnose_survivor(
        None,
        context,
        survivor,
        "candidate credential-value",
        load_settings(),
        "fixture",
        "groq",
        0,
        lambda call: None,
        credentials=("credential-value",),
    )
    assert "credential-value" not in prompts[0]
    assert "SURVIVOR" in prompts[0] and "[REDACTED]" in prompts[0]
