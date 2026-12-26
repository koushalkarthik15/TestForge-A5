"""Collection counters include each generation once and separate measurement work."""

from testforge.eval.accounting import case_provenance, collection_counters


def test_generation_mutation_is_included_once_for_a_multi_function_cohort() -> None:
    generation = {
        "run_id": "g",
        "counters": {
            "llm_calls": 2,
            "input_tokens": 20,
            "output_tokens": 10,
            "mutation_seconds": 7,
        },
    }
    counters = collection_counters(
        [generation, generation], [{"mutation_seconds": 3}, {"mutation_seconds": 4}], 90
    )
    assert counters == {
        "llm_calls": 2,
        "input_tokens": 20,
        "output_tokens": 10,
        "mutation_seconds": 14,
        "wall_seconds": 90,
    }


def test_no_call_case_does_not_inherit_previous_provider_provenance() -> None:
    assert case_provenance(None, {"real-provider"}) == ["no-model-calls"]
    assert case_provenance({"counters": {"llm_calls": 0}}, {"real-provider"}) == ["no-model-calls"]
    assert case_provenance({"counters": {"llm_calls": 1}}, {"real-provider"}) == ["real-provider"]


def test_measurement_tables_are_rebuilt_from_integrity_checked_events(tmp_path) -> None:
    import pytest

    from testforge.core.config import load_settings
    from testforge.eval.evidence import export_measurements, record_measurement
    from testforge.store.db import RunStore

    store = RunStore(tmp_path / "run.sqlite")
    row = {
        "method": "A",
        "repeat_index": 0,
        "function_ids": ["sample.py::f"],
        "mutation_score": None,
    }
    record_measurement(store, tmp_path, "run", load_settings(), row)
    assert export_measurements(store, tmp_path, "run") == [row]
    artifact = next((tmp_path / "objects").glob("*.json"))
    artifact.write_text("{}")
    with pytest.raises(ValueError, match="integrity"):
        export_measurements(store, tmp_path, "run")
    store.close()


def test_scored_measurement_requires_native_snapshot_evidence(tmp_path) -> None:
    import pytest

    from testforge.core.config import load_settings
    from testforge.eval.evidence import export_measurements, record_measurement
    from testforge.store.db import RunStore

    store = RunStore(tmp_path / "run.sqlite")
    record_measurement(
        store,
        tmp_path,
        "run",
        load_settings(),
        {"method": "A", "repeat_index": 0, "function_ids": ["f"], "mutation_score": 0.5},
    )
    with pytest.raises(ValueError, match="native snapshot"):
        export_measurements(store, tmp_path, "run")
    store.close()
