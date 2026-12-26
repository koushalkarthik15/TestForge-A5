from testforge.gen.contracts import WriterResponse, test_label
from testforge.gen.llm.provider import LLMRequest


def test_assertion_provenance_must_cover_actual_assertions() -> None:
    output = WriterResponse(
        test_code="def test_x():\n    assert 1 == 1\n    assert 2 == 2\n",
        assertions=[{"line": 2, "basis": "docstring", "note": "contract"}],
    )
    assert test_label(output) == "CHARACTERISATION"
    output.assertions.append(type(output.assertions[0])(line=3, basis="type_hint", note="hint"))
    assert test_label(output) == "SPEC_GROUNDED"
    assert test_label(WriterResponse(test_code="pass", assertions=[])) == "CHARACTERISATION"


def test_cache_identity_isolated_by_parameters_sample_and_provider() -> None:
    base = LLMRequest(
        provider="groq",
        model="model",
        role="writer",
        messages=[{"role": "user", "content": "hello"}],
        parameters={"temperature": 0.2},
    )
    assert base.cache_key != base.model_copy(update={"sample_index": 1}).cache_key
    assert base.cache_key != base.model_copy(update={"provider": "gemini"}).cache_key
    assert base.cache_key != base.model_copy(update={"parameters": {"temperature": 0.3}}).cache_key


def test_generated_function_state_schema_v5_matches_model() -> None:
    import json
    from pathlib import Path

    from testforge.core.models import FunctionState

    assert (
        json.loads(Path("docs/schemas/function-state-v5.json").read_text())
        == FunctionState.model_json_schema()
    )


def test_unavailable_declared_basis_is_not_spec_grounded() -> None:
    response = WriterResponse(
        test_code="def test_a():\n    assert 1==1\n",
        assertions=[{"line": 2, "basis": "docstring", "note": "claimed contract"}],
    )
    assert test_label(response, available_bases=set()) == "CHARACTERISATION"
