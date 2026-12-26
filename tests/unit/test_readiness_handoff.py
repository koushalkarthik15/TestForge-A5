"""Failed setup becomes readable evidence without duplicate identities."""

import json

from testforge.cli.failed_run import publish_readiness_failure
from testforge.core.config import load_settings
from testforge.store.queries import RunQueries


def test_failed_setup_is_registered_and_credential_safe(tmp_path):
    (tmp_path / "readiness.json").write_text(
        json.dumps(
            {
                "status": "blocked",
                "checks": [{"stage": "setup", "message": "credential-value"}],
            }
        )
    )
    report = publish_readiness_failure(
        tmp_path, load_settings(), "replay", 1, ("credential-value",)
    )
    query = RunQueries(tmp_path)
    assert query.report()["run_id"] == report["run_id"]
    artifact = query.artifact(report["readiness_artifact"])
    assert "credential-value" not in json.dumps(artifact)
    assert report["network_calls"] == 0
    assert query.view("metrics") is not None
    assert publish_readiness_failure(tmp_path, load_settings(), "replay", 1) is None


def test_unstarted_setup_does_not_fabricate_a_run(tmp_path):
    assert publish_readiness_failure(tmp_path, load_settings(), "replay", 1) is None
    assert not (tmp_path / "run.sqlite").exists()


def test_symlinked_readiness_is_not_registered(tmp_path):
    original = tmp_path / "outside.json"
    original.write_text(json.dumps({"status": "blocked", "checks": [{"message": "private"}]}))
    output = tmp_path / "output"
    output.mkdir()
    (output / "readiness.json").symlink_to(original)
    assert publish_readiness_failure(output, load_settings(), "replay", 1) is None
    assert not (output / "run.sqlite").exists()
