from testforge.core.config import load_settings
from testforge.core.models import FunctionState
from testforge.core.reasons import ReasonCode
from testforge.core.state_migrations import read_function_state
from testforge.exec.classifier import FailureEvidence
from testforge.gen.contracts import WriterResponse
from testforge.graph.nodes import finish_update, writer_update
from testforge.graph.routing import route


def test_method_b_does_not_repair_and_c_routes_logic_to_critic() -> None:
    state = FunctionState(function_id="a.py::f", source_hash="a" * 64)
    state = writer_update(state, WriterResponse(test_code="assert False", assertions=[]), "a1")
    state.phase = "routed"
    state.attempts[-1].failure = FailureEvidence(
        category="ASSERTION_MISMATCH", reason=ReasonCode.FAIL_ASSERTION_MISMATCH
    )
    assert route(state, load_settings()).destination == "critic"
    state.method = "B"
    assert route(state, load_settings()).destination == "finish"
    assert finish_update(state).status.value == "DONE_PARTIAL"


def test_foundation_state_migration_preserves_original() -> None:
    old = {"function_id": "a.py::f", "source_hash": "a" * 64}
    assert read_function_state(old, legacy_version=2).schema_v == 5
    assert "schema_v" not in old


def test_deferred_mutation_cannot_claim_target_met() -> None:
    import pytest
    from pydantic import ValidationError

    from testforge.core.models import FunctionStatus

    with pytest.raises(ValidationError, match="Mutation target requires"):
        FunctionState(
            function_id="a.py::f", source_hash="a" * 64, status=FunctionStatus.DONE_TARGET_MET
        )


def test_exhausted_mechanical_autofix_routes_to_critic_but_b_stays_single_pass() -> None:
    state = FunctionState(function_id="a.py::f", source_hash="a" * 64, method="C")
    state = writer_update(state, WriterResponse(test_code="broken Python", assertions=[]), "a:1")
    state.phase = "routed"
    state.attempts[-1].failure = FailureEvidence(
        category="SYNTAX_ERROR", reason=ReasonCode.FAIL_SYNTAX
    )
    assert route(state, load_settings()).destination == "autofix"
    state.attempts[-1].autofix_changes = ["No permitted mechanical repair available"]
    assert route(state, load_settings()).destination == "critic"
    state.method = "B"
    assert route(state, load_settings()).destination == "finish"
