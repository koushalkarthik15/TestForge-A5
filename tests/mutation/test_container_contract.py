"""Real Docker contracts; opt in explicitly, never replace execution with mocks."""

import os
from pathlib import Path

import pytest

from testforge.core.config import load_settings
from testforge.mutation.backends.cosmic_ray import CosmicRay
from testforge.mutation.container import WarmContainer
from testforge.mutation.operators import classify
from testforge.mutation.runner import Mutant, canary_normalize, normalize

pytestmark = pytest.mark.skipif(
    os.environ.get("TESTFORGE_DOCKER_TESTS") != "1",
    reason="requires built mutation image and Docker access",
)


def test_real_session_and_original_hashes(tmp_path: Path) -> None:
    target = tmp_path / "target"
    target.mkdir()
    source = "def f(x):\n    if x >= 1:\n        return x + 1\n    return 0\n"
    (target / "sample.py").write_text(source)
    (target / "test_sample.py").write_text(
        "from sample import f\ndef test_f():\n    assert f(1) == 2\n"
    )
    with WarmContainer(target, load_settings(), tmp_path / "evidence") as container:
        backend = CosmicRay(container)
        rows = backend.discover("sample.py")
        candidates = [r for r in rows if classify(source, str(r["mutated"]), 1, 4)]
        assert candidates
        row = next(
            r for r in candidates if r["operator"] == "core/ReplaceComparisonOperator_GtE_Gt"
        )
        mutant = Mutant.create(
            "sample.py",
            str(row["operator"]),
            int(str(row["occurrence"])),
            int(str(row["start"])),
            int(str(row["end"])),
            "comparison",
            source,
            str(row["mutated"]),
        )
        result = backend.run(mutant, ("test_sample.py::test_f",), 5)
        assert normalize(result.output, result.timed_out, result.native_status)[0] == "KILLED"
        assert (target / "sample.py").read_text() == source
    assert '"unchanged": true' in (tmp_path / "evidence/original-hashes.json").read_text()


def test_orchestrator_full_capped_records(tmp_path: Path) -> None:
    from testforge.mutation.orchestrator import MutationOrchestrator

    target = tmp_path / "fixture"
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
    (target / "test_sample.py").write_text(
        "from sample import f\ndef test_f():\n    assert f(1, True) is True\n"
    )
    output = tmp_path / "evidence"
    report = MutationOrchestrator(load_settings()).run(target, "sample.py", 3, 10, output)
    assert report["status"] == "complete"
    assert len(report["results"]) <= 30
    assert set(report["available_groups"]) == {
        "comparison",
        "arithmetic",
        "boolean",
        "negation",
        "numeric",
        "return",
    }
    assert {r["mutant"]["group"] for r in report["results"]} == set(report["available_groups"])
    assert [r["actual"] for r in report["canaries"]] == ["SURVIVED", "KILLED"]
    for result in report["results"]:
        assert result["backend"] == "cosmic-ray"
        assert result["backend_version"] == "8.7.0"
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
    assert report["seconds_per_mutant"] > 0
    assert (target / "sample.py").read_text() == source


def test_host_timeout_kills_descendants_and_warm_container_recovers(tmp_path: Path) -> None:
    target = tmp_path / "target"
    target.mkdir()
    (target / "sample.py").write_text("def f():\n    return 1\n")
    with WarmContainer(target, load_settings(), tmp_path / "evidence") as container:
        execution = container.execute(
            [
                "python",
                "-c",
                "import subprocess; subprocess.Popen(['python','-c','while True: pass']); "
                "exec('while True: pass')",
            ],
            1,
        )
        assert normalize(execution.output, execution.timed_out, "")[0] == "TIMEOUT"
        assert (
            container.execute(["python", "-c", "print('recovered')"], 5).output.strip()
            == "recovered"
        )
        noisy = container.execute(["python", "-c", "print('x' * (17 * 1024 * 1024))"], 5)
        assert noisy.native_status == "output-limit"
        assert not noisy.timed_out
        assert len(noisy.output.encode()) <= load_settings().sandbox_output_mb * 1024 * 1024
        processes = container.read("/proc/1/comm")
        assert processes.strip() == "sleep"


def test_collection_error_never_killed(tmp_path: Path) -> None:
    target = tmp_path / "target"
    target.mkdir()
    (target / "test_bad.py").write_text("import no_such_dependency_testforge\n")
    with WarmContainer(target, load_settings(), tmp_path / "evidence") as container:
        execution = container.execute(["python", "/opt/testforge/wrapper.py", "test_bad.py"], 5)
        assert normalize(execution.output, execution.timed_out, "killed")[0] == "ERROR"


def test_native_collection_error_survivor_rerun_and_loop_timeout(tmp_path: Path) -> None:
    target = tmp_path / "target"
    target.mkdir()
    source = "def f(x):\n    while x > 0:\n        x -= 1\n    return x\n"
    (target / "sample.py").write_text(source)
    (target / "test_sample.py").write_text(
        "from sample import f\ndef test_weak():\n    assert f(0) == 0\n"
    )
    with WarmContainer(target, load_settings(), tmp_path / "evidence") as container:
        backend = CosmicRay(container)
        rows = backend.discover("sample.py")
        row = next(r for r in rows if "x -= 0" in str(r["mutated"]))
        mutant = Mutant.create(
            "sample.py",
            str(row["operator"]),
            int(str(row["occurrence"])),
            int(str(row["start"])),
            int(str(row["end"])),
            "numeric",
            source,
            str(row["mutated"]),
        )
        weak = ("test_sample.py::test_weak",)
        backend.prepare([mutant], weak, 5)
        initial = backend.run(mutant, weak, 5)
        assert normalize(initial.output, initial.timed_out, initial.native_status)[0] == "SURVIVED"
        initial_session = backend.session
        container.docker(
            "exec",
            container.name,
            "python",
            "-c",
            "import pathlib; pathlib.Path('/work/repo/generated').mkdir()",
        )
        container.write(
            "/work/repo/generated/test_strong.py",
            "from sample import f\ndef test_loop():\n    assert f(2) == 0\n",
        )
        strong = ("generated/test_strong.py::test_loop",)
        loop = backend.run(mutant, strong, 5)
        assert backend.session != initial_session
        assert normalize(loop.output, loop.timed_out, loop.native_status)[0] == "TIMEOUT"
        container.write("/work/repo/test_bad.py", "import no_such_dependency_testforge\n")
        bad = ("test_bad.py",)
        backend.prepare([mutant], bad, 5)
        collection = backend.run(mutant, bad, 5)
        assert "killed" in collection.native_status.lower()
        assert (
            normalize(collection.output, collection.timed_out, collection.native_status)[0]
            == "ERROR"
        )


@pytest.mark.parametrize("backend", ["cosmic-ray", "mutmut", "inhouse"])
def test_repository_warning_policy_and_recovery(tmp_path: Path, backend: str) -> None:
    from testforge.mutation.runner import execution_reason

    target = tmp_path / "target"
    target.mkdir()
    source = 'def f(value):\n    return value == "Name"\n'
    policy = '[tool.pytest.ini_options]\nfilterwarnings = ["error"]\n'
    (target / "sample.py").write_text(source)
    (target / "pyproject.toml").write_text(policy)
    (target / "test_sample.py").write_text(
        'from sample import f\ndef test_f():\n    assert f("Name")\n'
    )
    settings = load_settings().model_copy(update={"mutation_backend": backend})
    with WarmContainer(target, settings, tmp_path / "evidence") as container:
        command = ["python", "/opt/testforge/wrapper.py", "test_sample.py"]
        baseline = container.execute(command, 10)
        assert normalize(baseline.output, baseline.timed_out, "")[0] == "SURVIVED"
        container.write("/work/repo/sample.py", source.replace(" == ", " is "))
        failure = container.execute(command, 10)
        status, wrapper_exit = normalize(failure.output, failure.timed_out, "")
        assert status == "ERROR"
        reason = execution_reason(failure, status, wrapper_exit)
        assert "Repository warning policy promoted SyntaxWarning" in reason
        assert "pyproject.toml" in reason
        container.write("/work/repo/sample.py", source.replace(" == ", " != "))
        subsequent = container.execute(command, 10)
        assert normalize(subsequent.output, subsequent.timed_out, "")[0] == "KILLED"
        container.write("/work/repo/sample.py", source)
        restored = container.execute(command, 10)
        assert normalize(restored.output, restored.timed_out, "")[0] == "SURVIVED"
    assert (target / "sample.py").read_text() == source
    assert (target / "pyproject.toml").read_text() == policy


def test_import_time_error_canary_is_killed(tmp_path: Path) -> None:
    target = tmp_path / "target"
    target.mkdir()
    source = "def decorate(function):\n    return function\n"
    (target / "sample.py").write_text(source)
    (target / "test_sample.py").write_text(
        "from sample import decorate\n@decorate\ndef test_value():\n    assert True\n"
    )
    with WarmContainer(target, load_settings(), tmp_path / "evidence") as container:
        baseline = container.execute(["python", "/opt/testforge/wrapper.py", "test_sample.py"], 10)
        assert (
            normalize(baseline.output, baseline.timed_out, baseline.native_status)[0] == "SURVIVED"
        )
        container.write(
            "/work/repo/sample.py",
            "def decorate(function):\n    raise RuntimeError('TESTFORGE_CANARY')\n",
        )
        error = container.execute(["python", "/opt/testforge/wrapper.py", "test_sample.py"], 10)
        assert normalize(error.output, error.timed_out, error.native_status)[0] == "ERROR"
        assert canary_normalize(
            error.output, error.timed_out, error.native_status, "sample.py"
        ) == ("KILLED", 1)
    assert (target / "sample.py").read_text() == source
