"""Optional runners must preserve shared selection and restoration contracts."""

import pytest

from testforge.core.config import load_settings
from testforge.mutation.backends import backend_version, create_backend
from testforge.mutation.backends.inhouse import mutations
from testforge.mutation.operators import classify


def test_backend_selection_and_unknown_name() -> None:
    for name, version in [("cosmic-ray", "8.7.0"), ("mutmut", "3.8.1"), ("inhouse", "1.0.0")]:
        settings = load_settings().model_copy(update={"mutation_backend": name})
        assert settings.mutation_backend == name
        runner = create_backend(name, None)
        assert (runner.name, runner.version) == (name, version)
        assert backend_version(name) == version
    with pytest.raises(ValueError, match="Unknown mutation backend"):
        create_backend("unknown", None)


def test_inhouse_generates_first_order_allowed_changes() -> None:
    source = (
        'def f(x: int, flag):\n    """unchanged"""\n    logger.info(2)\n'
        "    if not flag:\n        x = x + 1\n    if flag and x < 10:\n"
        "        return True\n    return False\n"
    )
    rows = mutations(source)
    groups = {classify(source, str(row["mutated"]), 1, 9) for row in rows}
    assert groups == {"comparison", "arithmetic", "boolean", "negation", "numeric", "return"}
    assert rows == mutations(source)
    for row in rows:
        assert '"""unchanged"""' in row["mutated"]
        assert "logger.info(2)" in row["mutated"]
        assert "x: int" in row["mutated"]
        compile(row["mutated"], "sample.py", "exec")


def test_inhouse_preserves_unicode_and_outside_source() -> None:
    source = '# café\ndef f():\n    label = "é"\n    return 1 + 2\n\nother = 7\n'
    for row in mutations(source):
        assert str(row["mutated"]).startswith('# café\ndef f():\n    label = "é"\n')
        assert str(row["mutated"]).endswith("\nother = 7\n")


def test_replay_binding_keeps_legacy_cosmic_and_rejects_other_backends(tmp_path) -> None:
    from testforge.gen.llm.replay import ReplayProvider, bind_mutation_backend

    directory = tmp_path / "legacy"
    directory.mkdir()
    (directory / "recorded.json").write_text("{}")
    bind_mutation_backend(ReplayProvider(directory), "cosmic-ray")
    with pytest.raises(ValueError, match="backend recording"):
        bind_mutation_backend(ReplayProvider(directory), "mutmut")
    assert not (directory / "mutation-backend.binding").exists()


def test_optional_recording_binding_is_explicit_and_preserves_other_recordings(tmp_path) -> None:
    from testforge.gen.llm.replay import RecordingProvider, ReplayProvider, bind_mutation_backend

    directory = tmp_path / "new"
    writer = RecordingProvider(None, directory, provenance="constructed")
    bind_mutation_backend(writer, "inhouse")
    bind_mutation_backend(ReplayProvider(directory), "inhouse")
    with pytest.raises(ValueError, match="backend recording"):
        bind_mutation_backend(ReplayProvider(directory), "mutmut")
    with pytest.raises(ValueError, match="backend recording"):
        bind_mutation_backend(ReplayProvider(directory), "cosmic-ray")


def test_optional_certification_does_not_enable_demo_without_review(tmp_path) -> None:
    import json

    from testforge.mutation.registry import BackendRegistry, implementation_fingerprint

    receipt = tmp_path / "receipt.json"
    data = dict(
        backend="mutmut",
        version="3.8.1",
        image_id="tested",
        implementation_fingerprint=implementation_fingerprint(),
        contracts={str(i): "passed" for i in range(1, 9)},
        evidence="actual.log",
    )
    receipt.write_text(json.dumps(data))
    assert not BackendRegistry(receipt).enabled("mutmut", "3.8.1", "tested")
    data["demo_approved"] = True
    receipt.write_text(json.dumps(data))
    assert BackendRegistry(receipt).enabled("mutmut", "3.8.1", "tested")


def test_inhouse_restores_disposable_source_after_execution_exception() -> None:
    from testforge.mutation.backends.inhouse import Inhouse
    from testforge.mutation.runner import Mutant

    source = "def f():\n    return 1\n"

    class Sandbox:
        def __init__(self):
            self.source = source

        def read(self, path):
            return self.source

        def write(self, path, value):
            self.source = value

        def execute(self, *args):
            raise RuntimeError("test infrastructure failure")

    sandbox = Sandbox()
    runner = Inhouse(sandbox)
    mutant = Mutant.create(
        "sample.py", "Constant", 0, 2, 2, "numeric", source, source.replace("1", "2")
    )
    runner.prepare([mutant], ("test_f.py",), 5)
    with pytest.raises(RuntimeError, match="infrastructure"):
        runner.run(mutant, ("test_f.py",), 5)
    assert sandbox.source == source


def test_kill_cache_identity_separates_backend_versions() -> None:
    from testforge.mutation.cache import compatibility_key

    keys = {
        compatibility_key("source", "tests", name, version, "operators", 0, 30)
        for name, version in [
            ("cosmic-ray", "8.7.0"),
            ("mutmut", "3.8.1"),
            ("inhouse", "1.0.0"),
            ("inhouse", "2.0.0"),
        ]
    }
    assert len(keys) == 4


def test_compare_keeps_enabled_backends_in_separate_outputs(tmp_path, monkeypatch) -> None:
    from types import SimpleNamespace

    import testforge.eval.backend_compare as comparison
    from testforge.mutation.runner import BACKEND_VERSIONS

    module = tmp_path / "testforge/eval/backend_compare.py"
    monkeypatch.setattr(comparison, "__file__", str(module))
    receipts = tmp_path / "docs/verification"
    receipts.mkdir(parents=True)
    for name in BACKEND_VERSIONS:
        (receipts / f"{name}-enablement.json").write_text("{}")
    monkeypatch.setattr(comparison.subprocess, "check_output", lambda *args, **kwargs: "image")
    monkeypatch.setattr(comparison.BackendRegistry, "require", lambda *args: None)
    monkeypatch.setattr(comparison.BackendRegistry, "enabled", lambda *args: True)
    outputs = []

    class Orchestrator:
        def __init__(self, settings):
            self.name = settings.mutation_backend

        def run(self, target, file, start, end, output, **kwargs):
            outputs.append(output)
            return dict(
                backend=self.name,
                backend_version=BACKEND_VERSIONS[self.name],
                score=dict(counts={"KILLED": 2, "SURVIVED": 1}),
            )

    monkeypatch.setattr(comparison, "MutationOrchestrator", Orchestrator)
    function = SimpleNamespace(
        file_path="sample.py", start_line=1, end_line=3, function_id="sample.py::f"
    )
    result = comparison.compare_checkpoint(
        tmp_path, tmp_path / "out", function, load_settings(), []
    )
    assert result["enabled_backends"] == 3
    assert {record["backend"] for record in result["backends"]} == set(BACKEND_VERSIONS)
    assert len(set(outputs)) == 3
    assert all("raw_score" not in record for record in result["backends"])


@pytest.mark.parametrize(
    "configured,flag,expected",
    [
        (None, "inhouse", "inhouse"),
        ("mutmut", None, "mutmut"),
        ("mutmut", "cosmic-ray", "cosmic-ray"),
    ],
)
def test_checkpoint_cli_honors_backend_and_config(
    tmp_path, monkeypatch, configured, flag, expected
) -> None:
    import sys

    import testforge.mutation.orchestrator as orchestrator
    from testforge.cli.__main__ import main

    selected = []

    class FixtureOrchestrator:
        def __init__(self, settings):
            selected.append(settings.mutation_backend)

        def run(self, *args, **kwargs):
            return dict(
                status="complete",
                backend=expected,
                backend_version=backend_version(expected),
                backend_enabled=False,
            )

    monkeypatch.setattr(orchestrator, "MutationOrchestrator", FixtureOrchestrator)
    argv = [
        "testforge",
        "mutation-check",
        str(tmp_path),
        "--file",
        "sample.py",
        "--start",
        "1",
        "--end",
        "2",
        "--output",
        str(tmp_path / "out"),
    ]
    if configured:
        config = tmp_path / "settings.yaml"
        config.write_text(f"mutation_backend: {configured}\n")
        argv += ["--config", str(config)]
    if flag:
        argv += ["--mutation-backend", flag]
    monkeypatch.setattr(sys, "argv", argv)
    main()
    assert selected == [expected]


def test_evaluation_rejects_target_recording_directory_before_binding(
    tmp_path, monkeypatch
) -> None:
    from testforge.eval.protocol import EvaluationProtocol
    from testforge.eval.runner import run_evaluation
    from testforge.gen.llm.replay import RecordingProvider

    target = tmp_path / "target"
    target.mkdir()
    cache = target / "recordings"
    settings = load_settings().model_copy(update={"mutation_backend": "inhouse"})
    protocol = EvaluationProtocol(
        function_ids=["sample.py::f"],
        provider="groq",
        model="constructed-fixture",
        max_total_tokens=100,
    )
    with pytest.raises(ValueError, match="outside the target"):
        run_evaluation(
            target,
            tmp_path / "output",
            settings,
            protocol,
            RecordingProvider(None, cache, provenance="constructed-fixture"),
        )
    assert not cache.exists()


def test_baseline_only_evaluation_needs_no_generation_recording(tmp_path, monkeypatch) -> None:
    import testforge.eval.runner as evaluation
    import testforge.gen.llm.replay as replay
    from testforge.eval.protocol import EvaluationProtocol

    def unexpected_binding(*args):
        raise AssertionError("Baseline-only evaluation must not bind a generation recording")

    def git_boundary(*args, **kwargs):
        raise RuntimeError("reached repository verification")

    monkeypatch.setattr(replay, "bind_mutation_backend", unexpected_binding)
    monkeypatch.setattr(evaluation.subprocess, "check_output", git_boundary)
    target = tmp_path / "target"
    target.mkdir()
    settings = load_settings().model_copy(update={"mutation_backend": "inhouse"})
    protocol = EvaluationProtocol(
        function_ids=["sample.py::f"],
        methods=["A"],
        provider="groq",
        model="constructed-fixture",
        max_total_tokens=100,
    )
    with pytest.raises(RuntimeError, match="repository verification"):
        evaluation.run_evaluation(
            target,
            tmp_path / "output",
            settings,
            protocol,
            replay.ReplayProvider(tmp_path / "absent-recordings"),
        )
