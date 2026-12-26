"""Constructed provider fixture, real isolated TF mutation/gain/acceptance evidence."""

import json
import os
from pathlib import Path

import pytest

from testforge.core.config import load_settings
from testforge.gen.llm.provider import LLMRequest, LLMResponse
from testforge.gen.llm.replay import RecordingProvider, ReplayProvider
from testforge.gen.tf_pipeline import generate_tf

pytestmark = pytest.mark.skipif(
    os.environ.get("TESTFORGE_DOCKER_TESTS") != "1", reason="requires certified Docker backend"
)


class BoundaryFixtureProvider:
    def __init__(self) -> None:
        self.writes = 0
        self.survivor_requests = 0

    def complete(self, request: LLMRequest) -> LLMResponse:
        if request.role == "writer":
            self.writes += 1
            result = {
                "test_code": (
                    "from sample import f\ndef test_boundaries():\n"
                    "    assert [f(x) for x in (-2,-1,0,1,2)] == [0,0,1,1,1]\n"
                ),
                "assertions": [{"line": 3, "basis": "docstring", "note": "nonnegative boundary"}],
            }
            if self.writes == 1:
                result["test_code"] = (
                    "from sample import f\ndef test_negative_smoke():\n    assert f(-1)>=0\n"
                )
        else:
            assert "SURVIVOR" in request.messages[0]["content"]
            assert "OBSERVED FAILURE" not in request.messages[0]["content"]
            self.survivor_requests += 1
            result = {
                "diagnosis": "weak_assertion",
                "evidence": ["constructed fixture"],
                "fix_instruction": "Test zero and negative/positive boundaries.",
                "suspects_source_bug": False,
            }
        return LLMResponse(
            content=json.dumps(result),
            model=request.model,
            input_tokens=40,
            output_tokens=40,
            network_calls=0,
        )


def test_real_tf_accepts_mutation_gain_and_replays(tmp_path: Path) -> None:
    target = tmp_path / "target"
    target.mkdir()
    original = (
        'def f(x):\n    "Return one for nonnegative input, otherwise zero."\n'
        "    result = 0\n    if x >= 0:\n        result = 1\n    return result\n"
    )
    (target / "sample.py").write_text(original)
    (target / "test_existing.py").write_text(
        "from sample import f\ndef test_weak():\n    assert f(1) >= 0\n"
    )
    cache = tmp_path / "recordings"
    fixture = BoundaryFixtureProvider()
    recorded = generate_tf(
        target,
        tmp_path / "recorded",
        load_settings(),
        model="constructed-fixture",
        provider=RecordingProvider(fixture, cache, provenance="constructed-fixture"),
        function_ids=["sample.py::f"],
        mode="constructed-record",
    )
    assert recorded["status"] == "completed", recorded
    assert all(recorded["invariants"].values())
    state = recorded["functions"][0]
    assert state["accepted_tests"], state
    assert fixture.survivor_requests > 0
    assert len(state["accepted_tests"]) == 2
    assert any(a["new_mutants"] for a in state["attempts"])
    assert state["status"] == "DONE_TARGET_MET", state
    assert (target / "sample.py").read_text() == original and not (target / "generated").exists()
    replay = generate_tf(
        target,
        tmp_path / "replay",
        load_settings(),
        model="constructed-fixture",
        provider=ReplayProvider(cache),
        method="TF-R",
        function_ids=["sample.py::f"],
        mode="replay",
    )
    assert replay["network_calls"] == 0
    assert replay["method"] == "TF-R"
    assert replay["functions"][0]["status"] == state["status"]
    assert (tmp_path / "recorded/generated.patch").read_bytes() == (
        tmp_path / "replay/generated.patch"
    ).read_bytes()


class SourceHypothesisFixture:
    def __init__(self) -> None:
        self.writes = 0

    def complete(self, request: LLMRequest) -> LLMResponse:
        import ast

        if request.role == "writer":
            self.writes += 1
            code = (
                "from sample import f\ndef test_doc():\n    assert f(1)==2\n"
                if self.writes == 1
                else "import pytest\nfrom sample import f as documented\n"
                '@pytest.mark.parametrize("case", [0])\n'
                "def test_second_contract(case):\n"
                '    "A separately worded specification check."\n'
                "    assert documented(1)==2\n"
            )
            line = next(n.lineno for n in ast.walk(ast.parse(code)) if isinstance(n, ast.Assert))
            response = {
                "test_code": code,
                "assertions": [{"line": line, "basis": "docstring", "note": "x+1 contract"}],
            }
        else:
            response = {
                "diagnosis": "wrong_expected_value",
                "evidence": ["constructed source hypothesis"],
                "fix_instruction": "Check the explicit docstring with independently worded setup.",
                "suspects_source_bug": True,
            }
        return LLMResponse(
            content=json.dumps(response),
            model=request.model,
            input_tokens=40,
            output_tokens=40,
            network_calls=0,
        )


def test_source_hypothesis_uses_two_prompts_and_three_actual_reruns(tmp_path: Path) -> None:
    target = tmp_path / "target"
    target.mkdir()
    source = (
        'def f(x):\n    "Return x plus one."\n    value=x\n    result=value\n    return result\n'
    )
    (target / "sample.py").write_text(source)
    (target / "test_existing.py").write_text(
        "from sample import f\ndef test_weak():\n    assert f(1)>=0\n"
    )
    report = generate_tf(
        target,
        tmp_path / "run",
        load_settings(),
        provider=SourceHypothesisFixture(),
        model="constructed-source-hypothesis",
        function_ids=["sample.py::f"],
        mode="constructed-fixture",
    )
    state = report["functions"][0]
    assert state["reason_code"] == "ESCALATE_POSSIBLE_SOURCE_BUG", state
    observations = state["source_bug_observations"]
    assert len(observations) == 2
    assert observations[0]["prompt_hash"] != observations[1]["prompt_hash"]
    assert all(o["actuals"] == ["1", "1", "1"] and o["expected"] == "2" for o in observations)
    assert state["mutation_current"] is not None
    assert all(report["invariants"].values())
    assert (target / "sample.py").read_text() == source


@pytest.mark.parametrize("method", ["TF", "TF-R"])
def test_uncovered_bootstrap_keeps_unavailable_baseline_and_requires_canaries(
    tmp_path: Path,
    method,
) -> None:
    target = tmp_path / "target"
    target.mkdir()
    source = (
        'def f(x):\n    "Return one for nonnegative input, otherwise zero."\n'
        "    result=0\n    if x>=0:\n        result=1\n    return result\n"
    )
    (target / "sample.py").write_text(source)
    (target / "test_existing.py").write_text("def test_smoke():\n    assert True\n")
    report = generate_tf(
        target,
        tmp_path / "run",
        load_settings(),
        provider=BoundaryFixtureProvider(),
        model="constructed-bootstrap",
        function_ids=["sample.py::f"],
        mode="constructed-fixture",
        method=method,
    )
    state = report["functions"][0]
    assert state["accepted_tests"], state
    assert state["mutation_baseline"] is None, "Pre-bootstrap mutation is unavailable, never zero"
    assert state["mutation_current"] is not None
    assert state["status"] == "DONE_TARGET_MET", state
    assert all(report["invariants"].values())
    events = [json.loads(line) for line in (tmp_path / "run/events.jsonl").read_text().splitlines()]
    first_accept = next(i for i, event in enumerate(events) if event["event"] == "TEST_ACCEPTED")
    canaries = [i for i, event in enumerate(events) if event["event"] == "MUTATION_CANARY_CHECKED"]
    assert canaries and min(canaries) > first_accept
    assert (target / "sample.py").read_text() == source

    health = report["mutation_health"]["sample.py::f"]
    assert health["selected_test_count"] > 0
    assert health["full_test_count"] >= health["selected_test_count"]
    assert health["set_requests"] >= 1
    assert health["matrix_requests"] >= health["matrix_hits"] >= 0
    assert health["canaries"]
    assert health["errors"] == health["timeouts"] == 0
    assert health["native_work_items"] > 0
    assert health["mutation_seconds"] > 0
    assert health["worker_seconds"] >= health["mutation_seconds"]
