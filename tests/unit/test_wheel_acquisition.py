"""Wheel locks require complete, immutable artifacts and honest failure states."""

import json
import zipfile

import pytest

from testforge.exec.wheels import lock_wheels, verify_wheel_lock


def wheel(folder, name="demo", version="1.0"):
    folder.mkdir(exist_ok=True)
    path = folder / f"{name}-{version}-py3-none-any.whl"
    with zipfile.ZipFile(path, "w") as archive:
        archive.writestr(
            f"{name}-{version}.dist-info/METADATA",
            f"Metadata-Version: 2.1\nName: {name}\nVersion: {version}\n",
        )
        archive.writestr(f"{name}/__init__.py", "")
    return path


def test_lock_contains_exact_versions_and_hashes(tmp_path):
    path = wheel(tmp_path / "wheels")
    lock = lock_wheels(tmp_path / "wheels", "plan-identity", "sha256:image", 8)
    assert lock["packages"][0]["name"] == "demo"
    assert lock["packages"][0]["version"] == "1.0"
    assert len(lock["packages"][0]["sha256"]) == 64
    (tmp_path / "lock.json").write_text(json.dumps(lock))
    verify_wheel_lock(tmp_path / "wheels", lock)
    path.write_bytes(b"corrupted")
    with pytest.raises(ValueError, match="hash|artifact"):
        verify_wheel_lock(tmp_path / "wheels", lock)


def test_duplicate_distribution_versions_are_rejected(tmp_path):
    wheel(tmp_path, version="1.0")
    wheel(tmp_path, version="2.0")
    with pytest.raises(ValueError, match="Duplicate"):
        lock_wheels(tmp_path, "plan", "image", 8)


def test_nonwheel_and_symlink_artifacts_are_rejected(tmp_path):
    (tmp_path / "package.tar.gz").write_bytes(b"source distribution")
    with pytest.raises(ValueError, match="wheel"):
        lock_wheels(tmp_path, "plan", "image", 8)


def test_wheel_metadata_must_match_filename(tmp_path):
    path = wheel(tmp_path)
    with zipfile.ZipFile(path, "w") as archive:
        archive.writestr("demo-1.0.dist-info/METADATA", "Name: other\nVersion: 2.0\n")
    with pytest.raises(ValueError, match="metadata"):
        lock_wheels(tmp_path, "plan", "image", 8)


def test_missing_and_added_artifacts_invalidate_lock(tmp_path):
    path = wheel(tmp_path)
    lock = lock_wheels(tmp_path, "plan", "image", 8)
    path.unlink()
    with pytest.raises(ValueError, match="artifact"):
        verify_wheel_lock(tmp_path, lock)


def test_size_budget_is_enforced(tmp_path):
    wheel(tmp_path)
    with pytest.raises(ValueError, match="budget"):
        lock_wheels(tmp_path, "plan", "image", 0)


def test_acquisition_rejects_blocked_plan_before_creating_output(tmp_path):
    from testforge.core.config import load_settings
    from testforge.exec.wheels import acquire_wheels

    with pytest.raises(ValueError, match="unblocked"):
        acquire_wheels({"status": "blocked"}, "sha256:image", tmp_path / "out", load_settings())
    assert not (tmp_path / "out").exists()


def test_failed_acquisition_retains_failure_and_cleans_container(tmp_path, monkeypatch):
    import subprocess

    from testforge.core.config import load_settings
    from testforge.exec.wheels import acquire_wheels

    commands = []

    def run(command, **kwargs):
        commands.append(command)
        if command[1] == "run":
            raise subprocess.CalledProcessError(1, command, stderr="private-server-text")
        return subprocess.CompletedProcess(command, 0)

    monkeypatch.setattr(subprocess, "run", run)
    plan = {
        "status": "inputs_resolved",
        "requirements": ["demo==1"],
        "constraints": [],
        "toolchain_constraints": [],
        "identity": "input-identity",
    }
    with pytest.raises(RuntimeError, match="acquisition failed"):
        acquire_wheels(plan, "sha256:" + "a" * 64, tmp_path / "out", load_settings())
    manifest = (tmp_path / "out/acquisition.json").read_text()
    assert json.loads(manifest)["status"] == "failed"
    assert "private-server-text" not in manifest
    assert commands[-1][1:3] == ["rm", "--force"]
    assert not (tmp_path / "out/wheel-lock.json").exists()


def test_interrupted_acquisition_retains_failure_and_cleans_container(tmp_path, monkeypatch):
    import subprocess

    from testforge.core.config import load_settings
    from testforge.exec.wheels import acquire_wheels

    commands = []

    def run(command, **kwargs):
        commands.append(command)
        if command[1] == "run":
            raise KeyboardInterrupt
        return subprocess.CompletedProcess(command, 0)

    monkeypatch.setattr(subprocess, "run", run)
    plan = {
        "status": "inputs_resolved",
        "requirements": [],
        "constraints": [],
        "toolchain_constraints": [],
        "identity": "input-identity",
    }
    with pytest.raises(KeyboardInterrupt):
        acquire_wheels(plan, "sha256:" + "a" * 64, tmp_path / "out", load_settings())
    assert json.loads((tmp_path / "out/acquisition.json").read_text())["status"] == "failed"
    assert commands[-1][1:3] == ["rm", "--force"]


def test_added_wheel_invalidates_existing_lock(tmp_path):
    wheel(tmp_path)
    lock = lock_wheels(tmp_path, "plan", "image", 8)
    wheel(tmp_path, name="another")
    with pytest.raises(ValueError, match="artifact"):
        verify_wheel_lock(tmp_path, lock)


def test_symlink_artifact_is_rejected(tmp_path):
    folder = tmp_path / "wheels"
    path = wheel(folder)
    (folder / "linked.whl").symlink_to(path)
    with pytest.raises(ValueError, match="wheel"):
        lock_wheels(folder, "plan", "image", 8)


def test_cleanup_failure_does_not_mark_acquisition_complete(tmp_path, monkeypatch):
    import subprocess
    from types import SimpleNamespace

    from testforge.core.config import load_settings
    from testforge.exec.wheels import acquire_wheels

    def run(command, **kwargs):
        return SimpleNamespace(returncode=1 if command[1] == "rm" else 0)

    monkeypatch.setattr(subprocess, "run", run)
    plan = {
        "status": "inputs_resolved",
        "requirements": ["demo==1.0"],
        "constraints": [],
        "toolchain_constraints": [],
        "identity": "input-identity",
    }
    monkeypatch.setattr(
        "testforge.exec.wheels.export_wheels", lambda name, dest, settings: wheel(dest)
    )
    with pytest.raises(RuntimeError, match="cleanup"):
        acquire_wheels(plan, "sha256:" + "a" * 64, tmp_path / "out", load_settings())
    assert json.loads((tmp_path / "out/acquisition.json").read_text())["status"] == "cleanup_failed"


def test_wheel_export_reads_running_container_and_checks_hash(tmp_path, monkeypatch):
    import hashlib
    import subprocess
    from types import SimpleNamespace

    from testforge.core.config import load_settings
    from testforge.exec.wheels import export_wheels

    data = wheel(tmp_path / "source").read_bytes()
    records = [
        {
            "name": "demo-1.0-py3-none-any.whl",
            "size": len(data),
            "sha256": hashlib.sha256(data).hexdigest(),
        }
    ]
    commands = []

    def run(command, **kwargs):
        commands.append(command)
        if kwargs.get("stdout") is not None:
            kwargs["stdout"].write(data)
            return SimpleNamespace(returncode=0)
        return SimpleNamespace(stdout=json.dumps(records))

    monkeypatch.setattr(subprocess, "run", run)
    destination = tmp_path / "exported"
    destination.mkdir()
    export_wheels("controlled-container", destination, load_settings())
    assert (destination / records[0]["name"]).read_bytes() == data
    assert all(command[1] == "exec" for command in commands)


def test_wheel_export_rejects_path_escape(tmp_path, monkeypatch):
    import subprocess
    from types import SimpleNamespace

    from testforge.core.config import load_settings
    from testforge.exec.wheels import export_wheels

    monkeypatch.setattr(
        subprocess,
        "run",
        lambda *a, **kw: SimpleNamespace(
            stdout=json.dumps([{"name": "../escape.whl", "size": 1, "sha256": "bad"}])
        ),
    )
    with pytest.raises(ValueError, match="filename"):
        export_wheels("controlled-container", tmp_path, load_settings())


def test_vendored_distribution_metadata_is_not_top_level_metadata(tmp_path):
    path = wheel(tmp_path)
    with zipfile.ZipFile(path, "a") as archive:
        archive.writestr(
            "demo/_vendor/another-2.0.dist-info/METADATA",
            "Metadata-Version: 2.1\nName: another\nVersion: 2.0\n",
        )
    lock = lock_wheels(tmp_path, "plan", "image", 8)
    assert [row["name"] for row in lock["packages"]] == ["demo"]
    verify_wheel_lock(tmp_path, lock)
