"""Recovery must reject mixed identities and retain already exported measurement rows."""

import pytest

from testforge.eval.recovery import validate_resume


def test_resume_rejects_identity_changes_and_duplicate_cases() -> None:
    manifest = {
        "image_id": "image",
        "protocol": {"methods": ["A", "B"], "repeats": 1, "function_ids": ["f"]},
    }
    row = {"method": "A", "repeat_index": 0, "function_ids": ["f"]}
    assert validate_resume(manifest, manifest, [row]) == {("A", 0, "f")}
    with pytest.raises(ValueError, match="manifest"):
        validate_resume(manifest, {**manifest, "image_id": "other"}, [row])
    with pytest.raises(ValueError, match="Duplicate"):
        validate_resume(manifest, manifest, [row, row])
    with pytest.raises(ValueError, match="planned"):
        validate_resume(manifest, manifest, [{**row, "repeat_index": 2}])


def test_zero_call_tf_recovery_does_not_require_bc_only_sample_metadata(tmp_path) -> None:
    import hashlib
    import json

    from testforge.core.config import load_settings
    from testforge.eval.recovery import recover_generation
    from testforge.store.db import RunStore

    settings = load_settings()
    config = settings.model_dump(mode="json")
    sources = {"sample.py": "a" * 64}
    manifest = {
        "generation_policy_hash": "policy",
        "effective_config": config,
        "target_files_hash": hashlib.sha256(
            json.dumps(sources, sort_keys=True).encode()
        ).hexdigest(),
        "protocol": {
            "provider": "groq",
            "model": "fixture",
            "mode": "replay",
            "function_ids": ["f"],
        },
    }
    report = {
        "run_id": "g",
        "status": "completed",
        "method": "TF",
        "provider": "groq",
        "model": "fixture",
        "mode": "replay",
        "generation_policy_hash": "policy",
        "effective_config": config,
        "selected_function_ids": ["f"],
        "counters": {"llm_calls": 0, "wall_seconds": 4},
        "functions": [],
    }
    (tmp_path / "report.json").write_text(json.dumps(report))
    (tmp_path / "analysis").mkdir()
    (tmp_path / "analysis/report.json").write_text(json.dumps({"target_file_hashes": sources}))
    store = RunStore(tmp_path / "run.sqlite")
    store.save("runs", "g", report)
    store.close()
    assert recover_generation(tmp_path, manifest, "TF", 1, settings)["run_id"] == "g"
