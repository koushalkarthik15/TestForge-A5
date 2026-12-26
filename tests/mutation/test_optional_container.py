"""Real optional-backend contracts inside the common isolated execution boundary."""

import json
import os
from pathlib import Path

import pytest

from testforge.core.config import load_settings
from testforge.mutation.backends import backend_version, create_backend
from testforge.mutation.container import WarmContainer
from testforge.mutation.operators import classify, sample
from testforge.mutation.orchestrator import MutationOrchestrator
from testforge.mutation.runner import Mutant, normalize

pytestmark = pytest.mark.skipif(
    os.environ.get("TESTFORGE_DOCKER_TESTS") != "1", reason="requires approved Docker checks"
)


@pytest.mark.parametrize("name", ["mutmut", "inhouse"])
def test_optional_full_contracts(tmp_path: Path, name: str) -> None:
    target = tmp_path / "target"
    target.mkdir()
    source = (
        "import logging\nlog = logging.getLogger(__name__)\n"
        'def f(x, flag):\n    """Keep this docstring."""\n'
        '    log.info("value", 123)\n'
        "    if not flag or x >= 1:\n        x = x + 1\n"
        "    if flag and x < 10:\n        return True\n"
        "    return False\n\ndef outside(x):\n    return x + 99\n"
    )
    (target / "sample.py").write_text(source)
    tests = "from sample import f\ndef test_f():\n    assert f(1, True) is True\n"
    (target / "test_sample.py").write_text(tests)
    settings = load_settings().model_copy(update={"mutation_backend": name})
    output = tmp_path / "evidence"
    report = MutationOrchestrator(settings).run(target, "sample.py", 3, 10, output)
    assert report["status"] == "complete", report
    assert set(report["available_groups"]) == {
        "comparison",
        "arithmetic",
        "boolean",
        "negation",
        "numeric",
        "return",
    }
    results = report["results"]
    assert 0 < len(results) <= 30
    assert {r["mutant"]["group"] for r in results} == set(report["available_groups"])
    mutants = [Mutant.model_validate(r["mutant"]) for r in results]
    assert sample(mutants, 30, settings.llm_seed, "sample.py::f") == sample(
        list(reversed(mutants)), 30, settings.llm_seed, "sample.py::f"
    )
    for result in results:
        assert result["backend"] == name
        assert result["backend_version"] == backend_version(name)
        assert {
            "mutant",
            "status",
            "status_reason",
            "wrapper_exit",
            "killed_by",
            "duration_s",
            "backend",
            "backend_version",
            "diff",
            "native_status",
        } <= result.keys()
        assert 3 <= result["mutant"]["start_line"] <= result["mutant"]["end_line"] <= 10
        assert result["status"] != "ERROR", result
        assert classify(source, result["mutant"]["mutated"], 3, 10)
    assert [c["actual"] for c in report["canaries"]] == ["SURVIVED", "KILLED"]
    assert report["seconds_per_mutant"] > 0
    assert (target / "sample.py").read_text() == source
    assert (target / "test_sample.py").read_text() == tests
    assert json.loads((output / "original-hashes.json").read_text())["unchanged"]


@pytest.mark.parametrize("name", ["mutmut", "inhouse"])
def test_optional_survivor_timeout_collection_and_restore(tmp_path: Path, name: str) -> None:
    target = tmp_path / "target"
    target.mkdir()
    source = "def f(x):\n    while x > 0:\n        x -= 1\n    return x\n"
    (target / "sample.py").write_text(source)
    (target / "test_sample.py").write_text(
        "from sample import f\ndef test_weak():\n    assert f(0) == 0\n"
    )
    settings = load_settings().model_copy(update={"mutation_backend": name})
    with WarmContainer(target, settings, tmp_path / "evidence") as container:
        backend = create_backend(name, container)
        rows = backend.discover("sample.py")
        row = next(r for r in rows if "x += 1" in str(r["mutated"]))
        mutant = Mutant.create(
            "sample.py",
            str(row["operator"]),
            int(str(row["occurrence"])),
            int(str(row["start"])),
            int(str(row["end"])),
            "arithmetic",
            source,
            str(row["mutated"]),
        )
        weak = ("test_sample.py::test_weak",)
        backend.prepare([mutant], weak, 5)
        result = backend.run(mutant, weak, 5)
        assert normalize(result.output, result.timed_out, result.native_status)[0] == "SURVIVED"
        container.write(
            "/work/repo/test_strong.py",
            "from sample import f\ndef test_loop():\n    assert f(2) == 0\n",
        )
        strong = ("test_strong.py::test_loop",)
        backend.prepare([mutant], strong, 5)
        result = backend.run(mutant, strong, 5)
        assert normalize(result.output, result.timed_out, result.native_status)[0] == "TIMEOUT"
        assert container.read("/work/repo/sample.py") == source
        container.write("/work/repo/test_bad.py", "import no_such_dependency_testforge\n")
        bad = ("test_bad.py",)
        backend.prepare([mutant], bad, 5)
        result = backend.run(mutant, bad, 5)
        assert normalize(result.output, result.timed_out, result.native_status)[0] == "ERROR"
        assert container.read("/work/repo/sample.py") == source
        backend.prepare([mutant], weak, 5)
        result = backend.run(mutant, weak, 5)
        assert normalize(result.output, result.timed_out, result.native_status)[0] == "SURVIVED"
    assert (target / "sample.py").read_text() == source


def test_mutmut_duplicate_method_names_stay_in_selected_class(tmp_path: Path) -> None:
    target = tmp_path / "target"
    target.mkdir()
    source = (
        "class A:\n    def f(self, x):\n        return x + 1\n\n"
        "class B:\n    def f(self, x):\n        return x + 2\n"
    )
    (target / "sample.py").write_text(source)
    settings = load_settings().model_copy(update={"mutation_backend": "mutmut"})
    with WarmContainer(target, settings, tmp_path / "evidence") as container:
        backend = create_backend("mutmut", container)
        rows = backend.discover("sample.py")
        owned = [row for row in rows if classify(source, str(row["mutated"]), 6, 7)]
        assert owned, "B.f must have its own mutations despite A.f sharing its name"
        assert all(
            str(row["mutated"]).startswith(source[: source.index("class B:")]) for row in owned
        )


@pytest.mark.parametrize("name", ["mutmut", "inhouse"])
def test_optional_pipeline_acceptance_and_recorded_replay(
    tmp_path: Path, name: str, monkeypatch
) -> None:
    from testforge.gen.llm.provider import LLMResponse
    from testforge.gen.llm.replay import RecordingProvider, ReplayProvider
    from testforge.gen.tf_pipeline import generate_tf
    from testforge.mutation.registry import BackendRegistry

    # Controlled certification fixtures may exercise the pipeline before public demo enablement.
    # Production calls retain the real registry gate, tested separately.
    monkeypatch.setattr(BackendRegistry, "require", lambda *args: None)

    class FixtureProvider:
        def complete(self, request):
            return LLMResponse(
                content=json.dumps(
                    dict(
                        test_code=(
                            "from sample import f\ndef test_boundaries():\n"
                            "    assert [f(x) for x in (-2,-1,0,1,2)] == [0,0,1,1,1]\n"
                        ),
                        assertions=[dict(line=3, basis="docstring", note="nonnegative boundary")],
                    )
                ),
                model=request.model,
                input_tokens=40,
                output_tokens=40,
                network_calls=0,
            )

    target = tmp_path / "target"
    target.mkdir()
    source = (
        'def f(x):\n    "Return one for nonnegative input, otherwise zero."\n'
        "    result = 0\n    if x >= 0:\n        result = 1\n    return result\n"
    )
    (target / "sample.py").write_text(source)
    (target / "test_existing.py").write_text(
        "from sample import f\ndef test_weak():\n    assert f(1) >= 0\n"
    )
    settings = load_settings().model_copy(update={"mutation_backend": name, "tau": 0.99})
    cache = tmp_path / "recordings"
    recorded = generate_tf(
        target,
        tmp_path / "recorded",
        settings,
        model="constructed-fixture",
        provider=RecordingProvider(FixtureProvider(), cache, provenance="constructed-fixture"),
        function_ids=["sample.py::f"],
        mode="constructed-contract",
    )
    assert recorded["status"] == "completed", recorded
    assert recorded["mutation_backend"] == name
    assert recorded["mutation_backend_version"] == backend_version(name)
    assert all(recorded["invariants"].values()), recorded["invariants"]
    assert recorded["functions"][0]["accepted_tests"], recorded["functions"][0]
    replayed = generate_tf(
        target,
        tmp_path / "replay",
        settings,
        model="constructed-fixture",
        provider=ReplayProvider(cache),
        function_ids=["sample.py::f"],
        mode="replay",
    )
    assert replayed["network_calls"] == 0
    assert all(replayed["invariants"].values())
    assert (tmp_path / "recorded/generated.patch").read_bytes() == (
        tmp_path / "replay/generated.patch"
    ).read_bytes()
    assert (target / "sample.py").read_text() == source
    assert not (target / "generated").exists()
