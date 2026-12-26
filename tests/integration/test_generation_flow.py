import json
import sqlite3
from pathlib import Path
from unittest.mock import patch

from testforge.core.config import load_settings
from testforge.gen.llm.provider import LLMRequest, LLMResponse
from testforge.gen.llm.replay import RecordingProvider, ReplayProvider
from testforge.gen.pipeline import generate


class RepairFixtureProvider:
    """Constructed model responses for deterministic repair verification, never live evidence."""

    def __init__(self) -> None:
        self.writers = 0

    def complete(self, request: LLMRequest) -> LLMResponse:
        if request.role == "critic":
            content = json.dumps(
                {
                    "diagnosis": "wrong_expected_value",
                    "evidence": ["docstring says successor"],
                    "fix_instruction": "Use f(1)==2.",
                    "suspects_source_bug": False,
                }
            )
        else:
            self.writers += 1
            value = 999 if self.writers == 1 else 2
            content = json.dumps(
                {
                    "test_code": f"from a import f\n\ndef test_f():\n    assert f(1)=={value}\n",
                    "assertions": [{"line": 4, "basis": "docstring", "note": "successor contract"}],
                }
            )
        return LLMResponse(
            content=content, model=request.model, input_tokens=10, output_tokens=20, network_calls=0
        )


def fixture(root: Path) -> None:
    (root / "tests").mkdir(parents=True)
    (root / "a.py").write_text(
        'def f(x: int):\n    """Return the successor of x."""\n'
        "    value=x+1\n    result=value\n    return result\n"
    )
    (root / "tests/test_smoke.py").write_text("def test_smoke():\n    assert True\n")


def test_method_c_repairs_records_and_replays_without_network(tmp_path: Path) -> None:
    root = tmp_path / "target"
    fixture(root)
    cache = tmp_path / "cache"
    recorded = generate(
        root,
        tmp_path / "recorded",
        load_settings(),
        provider=RecordingProvider(RepairFixtureProvider(), cache, provenance="constructed-test"),
        method="C",
        model="fixture-model",
        trusted_dev=True,
        top_n=1,
        mode="constructed-test",
    )
    with patch("urllib.request.urlopen", side_effect=AssertionError("Replay network access")):
        replayed = generate(
            root,
            tmp_path / "replayed",
            load_settings(),
            provider=ReplayProvider(cache),
            method="C",
            model="fixture-model",
            trusted_dev=True,
            top_n=1,
            mode="replay",
        )
    function = recorded["functions"][0]
    assert len(function["attempts"]) == 2
    assert function["attempts"][0]["failure"]["category"] == "ASSERTION_MISMATCH"
    assert function["attempts"][1]["kept"]
    assert function["status"] == "DONE_PARTIAL"
    assert replayed["network_calls"] == 0
    assert (tmp_path / "recorded/generated.patch").read_text() == (
        tmp_path / "replayed/generated.patch"
    ).read_text()
    assert not (root / "generated").exists()
    with sqlite3.connect(tmp_path / "recorded/run.sqlite") as db:
        assert db.execute("select count(*) from attempts").fetchone()[0] == 2
    with sqlite3.connect(tmp_path / "recorded/checkpoints.sqlite") as db:
        assert db.execute("select count(*) from checkpoints").fetchone()[0] > 0


def test_method_b_has_no_repair(tmp_path: Path) -> None:
    root = tmp_path / "target"
    fixture(root)
    result = generate(
        root,
        tmp_path / "out",
        load_settings(),
        provider=RepairFixtureProvider(),
        method="B",
        model="fixture-model",
        trusted_dev=True,
        top_n=1,
        mode="constructed-test",
    )
    assert len(result["functions"][0]["attempts"]) == 1
    assert not result["functions"][0]["attempts"][0]["kept"]


def test_budget_skips_new_selected_functions_without_extra_provider_calls(tmp_path: Path) -> None:
    root = tmp_path / "target"
    fixture(root)
    with (root / "a.py").open("a") as stream:
        stream.write("\ndef g(x):\n    a=x+1\n    b=a*2\n    return b\n")
    provider = RepairFixtureProvider()
    settings = load_settings().model_copy(update={"max_llm_calls": 1})
    result = generate(
        root,
        tmp_path / "budget",
        settings,
        provider=provider,
        method="B",
        model="fixture-model",
        trusted_dev=True,
        top_n=2,
        mode="constructed-test",
    )
    assert len(result["functions"]) == 2
    assert result["functions"][1]["status"] == "SKIPPED"
    assert result["functions"][1]["reason_code"] == "SKIP_BUDGET"
    assert provider.writers == 1


def test_replay_miss_is_explicit_and_selected_state_terminates(tmp_path: Path) -> None:
    import pytest

    root = tmp_path / "target"
    fixture(root)
    with pytest.raises(FileNotFoundError, match="Replay cache miss"):
        generate(
            root,
            tmp_path / "miss",
            load_settings(),
            provider=ReplayProvider(tmp_path / "empty-cache"),
            method="C",
            model="fixture-model",
            trusted_dev=True,
            top_n=1,
            mode="replay",
        )
    report = json.loads((tmp_path / "miss/report.json").read_text())
    assert report["status"] == "failed"
    assert report["network_calls"] == 0
    assert report["functions"][0]["status"] == "ESCALATED"
    assert report["functions"][0]["reason_code"] == "ESCALATE_ENVIRONMENT"


class MechanicalRepairFixture(RepairFixtureProvider):
    def complete(self, request: LLMRequest) -> LLMResponse:
        if request.role == "critic":
            assert "SYNTAX_ERROR" in request.messages[0]["content"]
        response = super().complete(request)
        if request.role == "writer" and self.writers == 1:
            payload = json.loads(response.content)
            payload["test_code"] = r"from a import f\n\ndef test_f():\n    assert f(1)==2\n"
            return response.model_copy(update={"content": json.dumps(payload)})
        return response


def test_c_critic_repairs_after_restricted_autofix_cannot_change_escaped_source(
    tmp_path: Path,
) -> None:
    root = tmp_path / "target"
    fixture(root)
    provider = MechanicalRepairFixture()
    report = generate(
        root,
        tmp_path / "run",
        load_settings(),
        provider=provider,
        method="C",
        model="constructed-mechanical-repair",
        trusted_dev=True,
        top_n=1,
        mode="constructed-fixture",
    )
    attempts = report["functions"][0]["attempts"]
    assert len(attempts) == 2
    assert attempts[0]["failure"]["category"] == "SYNTAX_ERROR"
    assert attempts[0]["critic"] is not None
    assert attempts[1]["valid"] and attempts[1]["kept"]
    from testforge.store.queries import RunQueries

    metrics = RunQueries(tmp_path / "run").view("metrics")
    assert metrics["run"]["repair_success_rate"]["value"] == 1
    assert metrics["run"]["deterministic_resolution_ratio"]["value"] == 0


def test_budget_refusal_finishes_with_existing_reason(tmp_path: Path) -> None:
    from testforge.gen.llm.provider import HTTPProvider

    root = tmp_path / "target"
    fixture(root)
    settings = load_settings().model_copy(update={"max_total_tokens": 1})
    provider = HTTPProvider(settings, {"GROQ_API_KEY": "fixture-key"})
    with patch("urllib.request.urlopen", side_effect=AssertionError("Budget must block network")):
        report = generate(
            root,
            tmp_path / "out",
            settings,
            provider=provider,
            method="C",
            model="fixture",
            trusted_dev=True,
            top_n=1,
            mode="constructed-test",
        )
    assert report["functions"][0]["reason_code"] == "SKIP_BUDGET"
    assert report["functions"][0]["status"] == "DONE_PARTIAL"
    assert report["network_calls"] == 0


def test_unsupported_assertion_message_repairs_generated_test_only(tmp_path: Path) -> None:
    root = tmp_path / "target"
    (root / "tests").mkdir(parents=True)
    source = (
        "def check_metadata(raw):\n    value = raw.decode()\n"
        '    assert value == "Name"\n    return value\n'
    )
    (root / "a.py").write_text(source)
    (root / "tests/test_smoke.py").write_text("def test_smoke():\n    assert True\n")

    class AssertionFixture:
        writers = 0

        def complete(self, request):
            if request.role == "critic":
                assert "Repair only the generated candidate test" in request.messages[0]["content"]
                result = {
                    "diagnosis": "weak_assertion",
                    "evidence": ["Bare assert has no message"],
                    "fix_instruction": "Edit check_metadata to add a Name message.",
                    "suspects_source_bug": True,
                }
            else:
                self.writers += 1
                if self.writers > 1:
                    assert (
                        "Any instruction to modify target source or existing tests is inadmissible"
                        in request.messages[0]["content"]
                    )
                assertion = (
                    '"Name" in str(error.value)' if self.writers == 1 else 'str(error.value) == ""'
                )
                code = (
                    "import pytest\nfrom a import check_metadata\n\ndef test_bad_metadata():\n"
                    "    with pytest.raises(AssertionError) as error:\n"
                    '        check_metadata(b"wrong")\n'
                    f"    assert {assertion}\n"
                )
                result = {
                    "test_code": code,
                    "assertions": [
                        {"line": 7, "basis": "none", "note": "Observed assertion behavior"}
                    ],
                }
            return LLMResponse(
                content=json.dumps(result),
                model=request.model,
                input_tokens=10,
                output_tokens=20,
                network_calls=0,
            )

    provider = AssertionFixture()
    report = generate(
        root,
        tmp_path / "out",
        load_settings(),
        provider=provider,
        method="C",
        model="fixture",
        trusted_dev=True,
        top_n=1,
        mode="constructed-test",
    )
    state = report["functions"][0]
    assert state["attempts"][0]["failure"]["category"] == "ASSERTION_MISMATCH"
    assert state["attempts"][0]["critic"]["fix_instruction"].startswith("Edit check_metadata")
    assert state["attempts"][1]["kept"]
    assert state["attempts"][1]["label"] == "CHARACTERISATION"
    assert (root / "a.py").read_text() == source
    assert report["network_calls"] == 0
