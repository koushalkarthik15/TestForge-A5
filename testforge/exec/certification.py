"""Certify exact prepared images using the maintained native contract suite."""

import hashlib
import json
import os
import signal
import subprocess
import sys
from pathlib import Path
from typing import Any, cast
from uuid import uuid4

from testforge.core.config import Settings
from testforge.core.resources import resource_path
from testforge.mutation.backends import backend_version
from testforge.mutation.orchestrator import MutationOrchestrator
from testforge.mutation.registry import BackendRegistry, implementation_fingerprint


class CandidatePlugin:
    """Scope candidate image selection to the isolated certification process."""

    def __init__(self, image: str, backend: str, results: str) -> None:
        self.image = image
        self.backend = backend
        self.results = Path(results)
        self.passed: list[str] = []
        self.original: Any = None
        self.patch: Any = None
        self.prefix = (
            "testforge-cert-"
            + hashlib.sha256(str(self.results.resolve()).encode()).hexdigest()[:16]
            + "-"
        )

    def pytest_configure(self, config: Any) -> None:
        import pytest

        from testforge.mutation import container

        self.original = container.image_for_backend
        original_init = container.WarmContainer.__init__
        self.patch = pytest.MonkeyPatch()

        def initialize(instance: Any, *args: Any, **kwargs: Any) -> None:
            original_init(instance, *args, **kwargs)
            instance.name = self.prefix + uuid4().hex

        self.patch.setattr(container, "image_for_backend", self.selected_image)
        self.patch.setattr(container.WarmContainer, "__init__", initialize)

    def selected_image(self, backend: str) -> str:
        return self.image if backend == self.backend else str(self.original(backend))

    def pytest_runtest_logreport(self, report: Any) -> None:
        if report.when == "call" and report.passed:
            self.passed.append(report.nodeid)

    def pytest_sessionfinish(self, session: Any, exitstatus: int) -> None:
        self.results.write_text(
            json.dumps({"exit_code": int(exitstatus), "passed": self.passed}) + "\n"
        )

    def pytest_unconfigure(self, config: Any) -> None:
        if self.patch is not None:
            self.patch.undo()


def certify_prepared_image(prepared_path: Path, settings: Settings) -> Path:
    """Keep v1 base approval separate from a v2 exact-image receipt."""
    prepared = json.loads(prepared_path.read_text())
    backend = settings.mutation_backend
    parent = resource_path(f"docs/verification/{backend}-enablement.json")
    version = backend_version(backend)
    BackendRegistry(parent).require(backend, version, prepared["base_image_id"])
    if prepared["status"] != "built":
        raise ValueError("Certification requires a completed prepared image")
    folder = prepared_path.parent / "certification"
    folder.mkdir(exist_ok=False)
    common = str(resource_path("tests/mutation/test_container_contract.py"))
    if backend == "cosmic-ray":
        nodes = [
            common + "::" + name
            for name in (
                "test_real_session_and_original_hashes",
                "test_orchestrator_full_capped_records",
                "test_host_timeout_kills_descendants_and_warm_container_recovers",
                "test_collection_error_never_killed",
                "test_native_collection_error_survivor_rerun_and_loop_timeout",
            )
        ]
    else:
        optional = str(resource_path("tests/mutation/test_optional_container.py"))
        nodes = [
            optional + f"::{name}[{backend}]"
            for name in (
                "test_optional_full_contracts",
                "test_optional_survivor_timeout_collection_and_restore",
            )
        ]
        if backend == "mutmut":
            nodes.append(optional + "::test_mutmut_duplicate_method_names_stay_in_selected_class")
    nodes.append(common + f"::test_repository_warning_policy_and_recovery[{backend}]")
    result_file = folder / "results.json"
    program = (
        "import pytest,sys; from testforge.exec.certification import CandidatePlugin; "
        "sys.exit(pytest.main(sys.argv[4:],plugins=[CandidatePlugin(sys.argv[1],sys.argv[2],sys.argv[3])]))"
    )
    prefix = CandidatePlugin(prepared["image_id"], backend, str(result_file)).prefix
    with (folder / "contracts.log").open("wb") as log:
        process = subprocess.Popen(
            [
                sys.executable,
                "-c",
                program,
                prepared["image_id"],
                backend,
                str(result_file),
                "-q",
                *nodes,
                "--basetemp",
                str(folder / "temporary"),
            ],
            cwd=folder,
            stdout=log,
            stderr=subprocess.STDOUT,
            start_new_session=True,
            env={
                **os.environ,
                "PYTEST_DISABLE_PLUGIN_AUTOLOAD": "1",
                "TESTFORGE_DOCKER_TESTS": "1",
                "LANGCHAIN_TRACING_V2": "false",
                "LANGSMITH_TRACING": "false",
            },
        )
        try:
            returncode = process.wait(timeout=settings.preparation_timeout_s * len(nodes))
        except BaseException:
            if process.poll() is None:
                try:
                    os.killpg(process.pid, signal.SIGINT)
                    process.wait(timeout=30)
                except subprocess.TimeoutExpired:
                    os.killpg(process.pid, signal.SIGKILL)
                    process.wait()
                except ProcessLookupError:
                    pass
            raise
        finally:
            remaining = subprocess.run(
                ["docker", "ps", "-a", "--filter", "name=" + prefix, "--format", "{{.Names}}"],
                check=True,
                capture_output=True,
                text=True,
                timeout=30,
            )
            for name in remaining.stdout.splitlines():
                if not name.startswith(prefix):
                    raise RuntimeError("Unexpected certification container ownership")
                subprocess.run(
                    ["docker", "rm", "--force", name], check=True, capture_output=True, timeout=30
                )
    result = json.loads(result_file.read_text()) if result_file.is_file() else {}
    if returncode or result.get("exit_code") != 0 or len(result.get("passed", [])) != len(nodes):
        raise RuntimeError(
            "Prepared image failed native contracts. Inspect certification/contracts.log."
        )
    report = MutationOrchestrator(settings, image=prepared["image_id"]).run(
        resource_path("demo_repo"),
        "demo/pricing.py",
        15,
        19,
        folder / "demo-checkpoint",
        covering=["tests/test_baseline.py::test_weak_tax"],
        function_id="demo/pricing.py::tax_amount",
    )
    if report["status"] != "complete" or not report["results"]:
        raise RuntimeError("Prepared image failed its actual-demo checkpoint")
    if [row["actual"] for row in cast(list[dict[str, Any]], report["canaries"])] != [
        "SURVIVED",
        "KILLED",
    ]:
        raise RuntimeError("Prepared image failed its demo canaries")

    def reference(path: Path) -> dict[str, str]:
        return {
            "path": str(path.resolve()),
            "sha256": hashlib.sha256(path.read_bytes()).hexdigest(),
        }

    receipt = {
        "schema_version": 2,
        "backend": backend,
        "version": version,
        "image_id": prepared["image_id"],
        "implementation_fingerprint": implementation_fingerprint(),
        "contracts": {str(i): "passed" for i in range(1, 9)},
        "parent_receipt": reference(parent),
        "preparation": reference(prepared_path),
        "wheel_lock": reference(Path(prepared["acquisition"]) / "wheel-lock.json"),
        "evidence": [
            reference(path)
            for path in (
                result_file,
                folder / "contracts.log",
                folder / "demo-checkpoint/report.json",
                folder / "demo-checkpoint/original-hashes.json",
                Path(common),
                resource_path("tests/mutation/test_optional_container.py"),
            )
        ],
        "demo_approved": backend == "cosmic-ray",
    }
    path = folder / "enablement.json"
    staged = path.with_suffix(".pending")
    staged.write_text(json.dumps(receipt, indent=2) + "\n")
    staged.replace(path)
    return path
