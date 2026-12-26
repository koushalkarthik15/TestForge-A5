"""Prepared images must bind their input lock and independent certification."""

import hashlib
import json

import pytest

from testforge.exec.prepared import preparation_recipe_hash, validate_acquisition


def test_recipe_identity_is_stable_and_complete():
    assert len(preparation_recipe_hash()) == 64
    assert preparation_recipe_hash() == preparation_recipe_hash()


def test_incomplete_acquisition_cannot_be_installed(tmp_path):
    (tmp_path / "acquisition.json").write_text(json.dumps({"status": "failed"}))
    with pytest.raises(ValueError, match="locked"):
        validate_acquisition(tmp_path, "expected")


def test_plan_mismatch_cannot_be_installed(tmp_path):
    (tmp_path / "acquisition.json").write_text(
        json.dumps({"status": "locked", "cleanup": "complete", "plan_identity": "other"})
    )
    with pytest.raises(ValueError, match="identity"):
        validate_acquisition(tmp_path, "expected")


def test_prepared_receipt_requires_valid_base_and_evidence(tmp_path):
    from testforge.mutation.registry import BackendRegistry, implementation_fingerprint

    receipt = tmp_path / "prepared.json"
    receipt.write_text(
        json.dumps(
            {
                "schema_version": 2,
                "backend": "cosmic-ray",
                "version": "8.7.0",
                "image_id": "candidate",
                "implementation_fingerprint": implementation_fingerprint(),
                "contracts": {str(i): "passed" for i in range(1, 9)},
                "evidence": [{"path": "missing", "sha256": "bad"}],
            }
        )
    )
    assert not BackendRegistry(receipt).enabled("cosmic-ray", "8.7.0", "candidate")


def test_legacy_receipt_stays_readable_and_unknown_version_is_blocked(tmp_path):
    from testforge.mutation.registry import BackendRegistry, implementation_fingerprint

    data = {
        "backend": "cosmic-ray",
        "version": "8.7.0",
        "image_id": "tested",
        "implementation_fingerprint": implementation_fingerprint(),
        "contracts": {str(i): "passed" for i in range(1, 9)},
        "evidence": "legacy.log",
    }
    path = tmp_path / "receipt.json"
    path.write_text(json.dumps(data))
    assert BackendRegistry(path).enabled("cosmic-ray", "8.7.0", "tested")
    data["schema_version"] = 3
    path.write_text(json.dumps(data))
    assert not BackendRegistry(path).enabled("cosmic-ray", "8.7.0", "tested")


def test_explicit_image_reaches_analysis_and_mutation_containers(tmp_path):
    from testforge.core.config import load_settings
    from testforge.exec.isolated import IsolatedExecutor
    from testforge.mutation.container import WarmContainer
    from testforge.mutation.orchestrator import MutationOrchestrator

    target = tmp_path / "target"
    target.mkdir()
    assert IsolatedExecutor(tmp_path / "analysis", image="candidate").image == "candidate"
    assert (
        WarmContainer(target, load_settings(), tmp_path / "artifacts", image="candidate").image
        == "candidate"
    )
    assert MutationOrchestrator(load_settings(), image="candidate").image == "candidate"


@pytest.mark.parametrize("tamper", ["wheel", "editable-proof", "editable-archive"])
def test_valid_v2_receipt_invalidates_on_artifact_tampering(tmp_path, tamper):
    import zipfile

    from testforge.exec.wheels import lock_wheels
    from testforge.mutation.registry import BackendRegistry, implementation_fingerprint

    wheel_dir = tmp_path / "wheels"
    wheel_dir.mkdir()
    wheel = wheel_dir / "demo-1.0-py3-none-any.whl"
    with zipfile.ZipFile(wheel, "w") as archive:
        archive.writestr("demo-1.0.dist-info/METADATA", "Name: demo\nVersion: 1.0\n")
    lock = lock_wheels(wheel_dir, "plan", "base", 8)
    lock_path = tmp_path / "wheel-lock.json"
    lock_path.write_text(json.dumps(lock))
    base = tmp_path / "base.json"
    base.write_text(
        json.dumps(
            {
                "schema_version": 1,
                "backend": "cosmic-ray",
                "version": "8.7.0",
                "image_id": "base",
                "implementation_fingerprint": implementation_fingerprint(),
                "contracts": {str(i): "passed" for i in range(1, 9)},
                "evidence": "controlled-base-proof",
            }
        )
    )
    proof = tmp_path / "prepared-image.json"
    proof.write_text(
        json.dumps(
            {
                "status": "built",
                "base_image_id": "base",
                "image_id": "candidate",
                "recipe_hash": preparation_recipe_hash(),
                "lock_identity": lock["identity"],
                "plan_identity": "plan",
            }
        )
    )
    evidence = tmp_path / "contracts.log"
    evidence.write_text("controlled passing contract proof")

    def ref(path):
        return {"path": str(path), "sha256": hashlib.sha256(path.read_bytes()).hexdigest()}

    editable_archive = tmp_path / "editable-install.tar"
    editable_archive.write_bytes(b"controlled editable archive")
    editable_proof = tmp_path / "editable-verification.json"
    editable_proof.write_text(
        json.dumps(
            {
                "status": "verified",
                "archive": str(editable_archive),
                "sha256": ref(editable_archive)["sha256"],
            }
        )
    )
    if tamper != "wheel":
        prepared = json.loads(proof.read_text())
        prepared["editable_target"] = ref(editable_proof)
        proof.write_text(json.dumps(prepared))

    receipt = tmp_path / "receipt.json"
    receipt.write_text(
        json.dumps(
            {
                "schema_version": 2,
                "backend": "cosmic-ray",
                "version": "8.7.0",
                "image_id": "candidate",
                "implementation_fingerprint": implementation_fingerprint(),
                "contracts": {str(i): "passed" for i in range(1, 9)},
                "parent_receipt": ref(base),
                "preparation": ref(proof),
                "wheel_lock": ref(lock_path),
                "evidence": [ref(evidence)],
            }
        )
    )
    assert BackendRegistry(receipt).enabled("cosmic-ray", "8.7.0", "candidate")
    artifact = {
        "wheel": wheel,
        "editable-proof": editable_proof,
        "editable-archive": editable_archive,
    }[tamper]
    artifact.write_bytes(b"corrupt")
    assert not BackendRegistry(receipt).enabled("cosmic-ray", "8.7.0", "candidate")


def test_cache_rejects_invalid_binding_without_network(tmp_path):
    from testforge.core.config import load_settings
    from testforge.exec.prepared import cached_environment, prepare_environment

    path = tmp_path / "binding.json"
    path.write_text("{broken")
    assert cached_environment(path, "plan", load_settings()) is None
    plan = {"status": "inputs_resolved", "identity": "plan"}
    assert (
        prepare_environment(
            tmp_path, plan, "image", {}, tmp_path / "out", load_settings(), mode="replay"
        )
        is None
    )


def test_malformed_registry_data_fails_closed(tmp_path):
    from testforge.mutation.registry import BackendRegistry

    path = tmp_path / "receipt.json"
    for content in ["[1,2]", "{broken"]:
        path.write_text(content)
        assert not BackendRegistry(path).enabled("cosmic-ray", "8.7.0", "image")


def test_modified_pip_lock_is_not_installable(tmp_path):
    import zipfile

    from testforge.exec.wheels import lock_wheels

    wheel_dir = tmp_path / "wheels"
    wheel_dir.mkdir()
    with zipfile.ZipFile(wheel_dir / "demo-1.0-py3-none-any.whl", "w") as archive:
        archive.writestr("demo-1.0.dist-info/METADATA", "Name: demo\nVersion: 1.0\n")
    lock = lock_wheels(wheel_dir, "plan", "image", 8)
    (tmp_path / "wheel-lock.json").write_text(json.dumps(lock))
    (tmp_path / "acquisition.json").write_text(
        json.dumps(
            {
                "status": "locked",
                "cleanup": "complete",
                "plan_identity": "plan",
                "image_id": "image",
                "lock_identity": lock["identity"],
            }
        )
    )
    (tmp_path / "requirements.lock").write_text("different==99\n")
    with pytest.raises(ValueError, match="requirements"):
        validate_acquisition(tmp_path, "plan")


@pytest.fixture
def locked_acquisition(tmp_path):
    import zipfile

    from testforge.exec.wheels import lock_wheels, wheel_requirements

    folder = tmp_path / "acquisition"
    wheels = folder / "wheels"
    wheels.mkdir(parents=True)
    with zipfile.ZipFile(wheels / "demo-1.0-py3-none-any.whl", "w") as archive:
        archive.writestr("demo-1.0.dist-info/METADATA", "Name: demo\nVersion: 1.0\n")
    lock = lock_wheels(wheels, "plan", "base", 8)
    (folder / "wheel-lock.json").write_text(json.dumps(lock))
    (folder / "requirements.lock").write_text(wheel_requirements(lock))
    (folder / "acquisition.json").write_text(
        json.dumps(
            {
                "status": "locked",
                "cleanup": "complete",
                "image_id": "base",
                "plan_identity": "plan",
                "lock_identity": lock["identity"],
            }
        )
    )
    return folder


def test_offline_image_build_preserves_runner_and_toolchain(
    locked_acquisition, tmp_path, monkeypatch
):
    import subprocess
    from types import SimpleNamespace

    from testforge.core.config import load_settings
    from testforge.exec.prepared import build_prepared_image

    commands = []

    def run(command, **kwargs):
        commands.append(command)
        text = b"candidate"
        if command[1:3] == ["image", "inspect"]:
            text = b"10001:10001\n"
        return SimpleNamespace(stdout=text, returncode=0)

    monkeypatch.setattr(subprocess, "run", run)
    measured = {
        "dependency_check": 0,
        "python": "3.12.16",
        "packages": {"pytest": "9.2.0", "demo": "1.0"},
    }
    monkeypatch.setattr("testforge.exec.prepared.inspect_runtime", lambda *a: measured)
    report = build_prepared_image(
        locked_acquisition,
        tmp_path / "built",
        load_settings(),
        expected_plan="plan",
        base_runtime={"python": "3.12.16", "packages": {"pytest": "9.2.0"}},
    )
    assert report["status"] == "built"
    assert report["certification"].startswith("unavailable")
    start = next(c for c in commands if c[1] == "run")
    assert start[start.index("--network") + 1] == "none"
    assert start[start.index("--user") + 1] == "0:0"
    install = next(c for c in commands if "install" in c)
    assert "--no-index" in install and "--require-hashes" in install and "--no-deps" in install
    assert not any(
        command[1] == "exec" and "python" in command
        for command in commands[commands.index(install) + 1 :]
    )
    commit = next(c for c in commands if c[1] == "commit")
    assert "USER 10001:10001" in commit
    assert any(c[1:3] == ["rm", "--force"] for c in commands)


def test_image_build_rejects_changed_toolchain(locked_acquisition, tmp_path, monkeypatch):
    import subprocess
    from types import SimpleNamespace

    from testforge.core.config import load_settings
    from testforge.exec.prepared import build_prepared_image

    monkeypatch.setattr(
        subprocess, "run", lambda *a, **kw: SimpleNamespace(stdout=b"candidate", returncode=0)
    )
    monkeypatch.setattr(
        "testforge.exec.prepared.inspect_runtime",
        lambda *a: {
            "dependency_check": 0,
            "python": "3.12.16",
            "packages": {"pytest": "8.0", "demo": "1.0"},
        },
    )
    with pytest.raises(RuntimeError, match="preparation failed"):
        build_prepared_image(
            locked_acquisition,
            tmp_path / "built",
            load_settings(),
            expected_plan="plan",
            base_runtime={"python": "3.12.16", "packages": {"pytest": "9.2.0"}},
        )
    assert json.loads((tmp_path / "built/prepared-image.json").read_text())["status"] == "failed"


def test_changed_source_inputs_block_before_acquisition(tmp_path, monkeypatch):
    from testforge.core.config import load_settings
    from testforge.exec.prepared import prepare_environment

    (tmp_path / "pyproject.toml").write_text("[project]\n")
    plan = {
        "status": "inputs_resolved",
        "identity": "plan",
        "input_hashes": {"pyproject.toml": "wrong"},
    }
    with pytest.raises(ValueError, match="inputs changed"):
        prepare_environment(
            tmp_path, plan, "image", {}, tmp_path / "out", load_settings(), mode="live-record"
        )


def test_interrupted_image_build_retains_failure_and_cleans_container(
    locked_acquisition, tmp_path, monkeypatch
):
    import subprocess
    from types import SimpleNamespace

    from testforge.core.config import load_settings
    from testforge.exec.prepared import build_prepared_image

    commands = []

    def run(command, **kwargs):
        commands.append(command)
        if "install" in command:
            raise KeyboardInterrupt
        return SimpleNamespace(stdout=b"", returncode=0)

    monkeypatch.setattr(subprocess, "run", run)
    with pytest.raises(KeyboardInterrupt):
        build_prepared_image(
            locked_acquisition,
            tmp_path / "interrupted",
            load_settings(),
            expected_plan="plan",
            base_runtime={"python": "3.12", "packages": {}},
        )
    report = json.loads((tmp_path / "interrupted/prepared-image.json").read_text())
    assert report["status"] == "failed"
    assert report["failure_type"] == "KeyboardInterrupt"
    assert not any(command[1] == "commit" for command in commands)
    assert commands[-1][1:3] == ["rm", "--force"]
