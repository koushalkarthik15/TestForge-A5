"""Preparation joins preserve bounded waits, original inputs and cache validation."""

import threading
from concurrent.futures import ThreadPoolExecutor

import pytest

from testforge.exec.guard import execution_guard


def test_waiting_execution_lock_joins_after_owner_releases(tmp_path):
    path = tmp_path / "prepare.lock"
    entered = threading.Event()
    finished = threading.Event()

    def join():
        entered.set()
        with execution_guard(path, wait_s=2):
            finished.set()

    with ThreadPoolExecutor() as pool:
        with execution_guard(path):
            future = pool.submit(join)
            assert entered.wait(1)
            assert not finished.wait(0.05)
        future.result(timeout=3)
    assert finished.is_set()


def test_waiting_lock_has_a_bounded_timeout_and_recovers(tmp_path):
    path = tmp_path / "prepare.lock"
    with execution_guard(path):
        with pytest.raises(RuntimeError, match="Timed out"):
            with execution_guard(path, wait_s=0.02):
                pytest.fail("Concurrent ownership")
    with execution_guard(path, wait_s=0.02):
        pass


def test_waiting_lock_releases_after_failure(tmp_path):
    path = tmp_path / "prepare.lock"
    with pytest.raises(ValueError):
        with execution_guard(path, wait_s=1):
            raise ValueError("fixture")
    with execution_guard(path):
        pass


def test_preparation_lock_cannot_follow_symlink(tmp_path):
    path = tmp_path / "prepare.lock"
    victim = tmp_path / "original"
    victim.write_text("unchanged")
    path.symlink_to(victim)
    with pytest.raises(OSError):
        with execution_guard(path, wait_s=1):
            pytest.fail("Followed a symlink")
    assert victim.read_text() == "unchanged"


@pytest.mark.parametrize("outcome", ["reuse", "owner-failure", "changed-input"])
def test_concurrent_preparations_recheck_cache_and_inputs(tmp_path, monkeypatch, outcome):
    import hashlib
    import json
    from contextlib import contextmanager

    from testforge.core.config import load_settings
    from testforge.exec import prepared

    target = tmp_path / "target"
    target.mkdir()
    metadata = target / "pyproject.toml"
    metadata.write_text("[project]\n")
    plan = {
        "status": "inputs_resolved",
        "identity": "controlled-plan",
        "package": {"enabled": False},
        "input_hashes": {"pyproject.toml": hashlib.sha256(metadata.read_bytes()).hexdigest()},
    }
    owner_started = threading.Event()
    waiter_started = threading.Event()
    release_owner = threading.Event()
    calls = []
    attempts = []
    mutex = threading.Lock()

    @contextmanager
    def observed_lock(path, *, wait_s):
        with mutex:
            attempts.append(path)
            waiter = len(attempts) == 2
        if waiter:
            waiter_started.set()
        with execution_guard(path, wait_s=wait_s):
            if waiter and outcome == "changed-input":
                metadata.write_text("[project]\nname='changed'\n")
            yield

    def acquire(plan, image, output, settings):
        calls.append(output)
        output.mkdir(parents=True)
        if len(calls) == 1:
            owner_started.set()
            assert release_owner.wait(3)
            if outcome == "owner-failure":
                raise RuntimeError("controlled owner failure")

    def build(acquisition, output, settings, **kwargs):
        output.mkdir()
        data = {"image_id": "candidate", "runtime": {"python": "3.12"}}
        (output / "prepared-image.json").write_text(json.dumps(data))
        return data

    def certify(path, settings):
        receipt = path.parent / "receipt.json"
        receipt.write_text("controlled certification proof")
        return receipt

    monkeypatch.setattr(prepared, "execution_guard", observed_lock)
    monkeypatch.setattr("testforge.exec.wheels.acquire_wheels", acquire)
    monkeypatch.setattr(prepared, "build_prepared_image", build)
    monkeypatch.setattr("testforge.exec.certification.certify_prepared_image", certify)
    monkeypatch.setattr("testforge.mutation.registry.BackendRegistry.enabled", lambda *args: True)
    monkeypatch.setattr(prepared, "inspect_runtime", lambda *args: {"python": "3.12"})

    def prepare(name):
        return prepared.prepare_environment(
            target, plan, "base", {}, tmp_path / name, load_settings(), mode="live-record"
        )

    with ThreadPoolExecutor() as pool:
        owner = pool.submit(prepare, "owner")
        assert owner_started.wait(2)
        waiter = pool.submit(prepare, "waiter")
        try:
            assert waiter_started.wait(2)
        finally:
            release_owner.set()
        if outcome == "owner-failure":
            with pytest.raises(RuntimeError, match="controlled owner"):
                owner.result(timeout=4)
            assert waiter.result(timeout=4)["cache"] == "built"
            assert len(calls) == 2
        else:
            assert owner.result(timeout=4)["cache"] == "built"
            if outcome == "changed-input":
                with pytest.raises(ValueError, match="inputs changed"):
                    waiter.result(timeout=4)
            else:
                assert waiter.result(timeout=4)["cache"] == "hit"
                assert not (tmp_path / "waiter/dependency-acquisition").exists()
            assert len(calls) == 1
    assert len(set(attempts)) == 1
