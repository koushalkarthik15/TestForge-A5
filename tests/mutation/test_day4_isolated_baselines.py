"""Actual isolated B/C generation; provider responses are explicitly constructed."""

import json
import os
from pathlib import Path

import pytest

from testforge.core.config import load_settings
from testforge.gen.llm.provider import LLMRequest, LLMResponse
from testforge.gen.pipeline import generate

pytestmark = pytest.mark.skipif(
    os.environ.get("TESTFORGE_DOCKER_TESTS") != "1", reason="opt-in real Docker execution"
)


class CandidateProvider:
    def complete(self, request: LLMRequest) -> LLMResponse:
        assert request.role == "writer", "B/C valid single pass needs no Critic"
        return LLMResponse(
            content=json.dumps(
                {
                    "test_code": "from a import f\n\ndef test_f():\n    assert f(1)==2\n",
                    "assertions": [{"line": 4, "basis": "docstring", "note": "successor"}],
                }
            ),
            model=request.model,
            input_tokens=10,
            output_tokens=20,
            network_calls=0,
        )


@pytest.mark.parametrize("method", ["B", "C"])
def test_baselines_use_isolation_without_mutation_feedback(tmp_path: Path, method: str) -> None:
    root = tmp_path / "target"
    (root / "tests").mkdir(parents=True)
    source = (
        'def f(x):\n    """Return successor."""\n'
        "    value=x+1\n    result=value\n    return result\n"
    )
    (root / "a.py").write_text(source)
    (root / "tests/test_smoke.py").write_text("def test_smoke():\n    assert True\n")
    report = generate(
        root,
        tmp_path / "run",
        load_settings(),
        provider=CandidateProvider(),
        method=method,
        model="constructed-fixture",
        trusted_dev=False,
        isolated=True,
        function_ids=["a.py::f"],
    )
    assert report["execution_mode"] == "docker isolated"
    assert report["network_calls"] == 0
    state = report["functions"][0]
    assert len(state["attempts"]) == 1 and state["attempts"][0]["kept"]
    assert state["mutation_current"] is None
    assert (root / "a.py").read_text() == source
    assert not (root / "generated").exists()
