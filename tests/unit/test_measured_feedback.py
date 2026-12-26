"""Measured context is bounded, provenance-labelled and preserves unavailable values."""

from types import SimpleNamespace

from testforge.gen.feedback import measured_feedback


def test_coverage_stays_owned_and_unavailable_is_explicit():
    function = SimpleNamespace(owned_lines=[3, 4, 5])
    state = SimpleNamespace(attempts=[], accepted_tests=[])
    missing = measured_feedback(function, state, None)
    assert "unavailable" in missing
    measured = SimpleNamespace(
        available=True, missing_lines=[3, 999], missing_branches=[(4, 5), (999, 5)]
    )
    text = measured_feedback(function, state, measured)
    assert "999" not in text
    assert "[4, 5]" in text


def test_tf_retry_stops_identical_candidate_and_preserves_repair_feedback(monkeypatch):
    from testforge.core.config import load_settings
    from testforge.core.models import FunctionState
    from testforge.core.reasons import ReasonCode
    from testforge.gen.contracts import WriterResponse
    from testforge.gen.pipeline import FunctionRuntime
    from testforge.gen.tf_runtime import TFRuntime
    from testforge.graph.state import AttemptRecord

    response = WriterResponse(test_code="def test_f():\n    assert f(0) == 1\n", assertions=[])
    state = FunctionState(
        function_id="sample.py::f",
        source_hash="a" * 64,
        feedback="actual repair instruction",
        attempts=[AttemptRecord(attempt_id=str(i), number=i, writer=response) for i in (1, 2)],
    )
    observed = []

    def write(self, current):
        observed.append(current.feedback)
        return current

    monkeypatch.setattr(FunctionRuntime, "writer", write)
    runtime = object.__new__(TFRuntime)
    runtime.function = SimpleNamespace(owned_lines=[3])
    runtime.measurements = {}
    runtime.settings = load_settings()
    runtime.filename = "test_sample.py"
    result = runtime.writer(state)
    assert result.reason_code == ReasonCode.STOP_REPETITION
    assert result.phase == "finish"
    assert result.feedback == "actual repair instruction"
    assert "recent_candidates" in observed[0] and "actual repair instruction" in observed[0]
    assert observed[0].count("MEASURED FEEDBACK") == 1


def test_survivor_critic_budget_refusal_keeps_budget_stop(monkeypatch):
    from testforge.core.config import load_settings
    from testforge.core.models import FunctionState
    from testforge.core.reasons import ReasonCode
    from testforge.gen import tf_runtime
    from testforge.gen.contracts import WriterResponse
    from testforge.gen.llm.provider import BudgetExceeded
    from testforge.graph.state import AttemptRecord

    def refuse(*args, **kwargs):
        raise BudgetExceeded(
            dict(
                role="critic",
                setting="max_total_tokens",
                calls=1,
                call_limit=12,
                tokens=100,
                token_limit=100,
                reservation=200,
                input_allowance=100,
                max_output=100,
            ),
            [],
        )

    monkeypatch.setattr(tf_runtime, "diagnose_survivor", refuse)
    runtime = object.__new__(tf_runtime.TFRuntime)
    runtime.settings = load_settings()
    runtime.mutation = SimpleNamespace(
        current=SimpleNamespace(
            results=[
                SimpleNamespace(
                    status="SURVIVED",
                    mutant=SimpleNamespace(group="return", start_line=3, mutant_key="x"),
                )
            ]
        )
    )
    runtime.context = None
    runtime.provider = None
    runtime.model = "fixture"
    runtime.provider_name = "groq"
    runtime.sample_index = 0
    runtime.credentials = ()
    state = FunctionState(
        function_id="sample.py::f",
        source_hash="a" * 64,
        attempts=[
            AttemptRecord(
                attempt_id="1",
                number=1,
                writer=WriterResponse(
                    test_code="def test_f():\n    assert f(0) == 1\n",
                    assertions=[],
                ),
            )
        ],
    )
    result = runtime.critic(state)
    assert result.reason_code == ReasonCode.SKIP_BUDGET
    assert result.phase == "finish"
    assert result.network_calls == 0
