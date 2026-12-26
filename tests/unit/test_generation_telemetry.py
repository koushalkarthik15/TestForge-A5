"""Counting cache requests must preserve actual accepted-test SQLite evidence."""

from pathlib import Path

from testforge.gen.telemetry import ObservedKillMatrix
from testforge.mutation.cache import KillMatrix


def test_counting_wrapper_keeps_rejected_and_changed_test_kills_unusable(tmp_path: Path) -> None:
    observed = ObservedKillMatrix(KillMatrix(tmp_path / "matrix.sqlite"))
    observed.record("source", "mutant", "testhash", "tests/test_f.py::test_f", accepted=False)
    assert observed.lookup("source", "mutant", {"testhash"}) is None
    observed.record("source", "mutant", "testhash", "tests/test_f.py::test_f", accepted=True)
    assert observed.lookup("source", "mutant", {"changed"}) is None
    assert observed.lookup("source", "mutant", {"testhash"}) == "tests/test_f.py::test_f"
    assert observed.lookup_requests == 3
    assert observed.lookup_hits == 1
    observed.close()


def test_native_seconds_per_mutant_uses_observed_work_not_selected_cap() -> None:
    from testforge.store.metrics import mutation_health_views

    views, total = mutation_health_views(
        {
            "f": {"mutation_seconds": 12, "native_work_items": 4},
            "not_started": {"set_requests": 0},
            "zero_work": {"mutation_seconds": 0, "native_work_items": 0, "set_requests": 1},
        }
    )
    assert views["f"]["seconds_per_mutant"] == 3
    assert views["not_started"]["seconds_per_mutant"] is None
    assert total["seconds_per_mutant"] == 3
    _, incomplete = mutation_health_views({"old": {"mutation_seconds": 12}})
    assert incomplete["seconds_per_mutant"] is None
