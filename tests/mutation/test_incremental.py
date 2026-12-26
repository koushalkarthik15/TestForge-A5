"""Day 3 incremental mutation decisions must not manufacture acceptance evidence."""

from pathlib import Path

from testforge.core.reasons import ReasonCode
from testforge.mutation.cache import KillMatrix, compatibility_key
from testforge.mutation.policy import early_stop, marginal_kills, suspected_equivalent


def test_early_bounds_are_iteration_only_and_disable_on_error() -> None:
    assert early_stop(10, 7, 7, 0.7, False) == ReasonCode.STOP_MUTATION_TARGET_MET
    assert early_stop(10, 4, 0, 0.7, False) == ReasonCode.STOP_MUTATION_TARGET_IMPOSSIBLE
    assert early_stop(0, 0, 0, 0.7, False) is None
    assert early_stop(10, 7, 7, 0.7, True) is None


def test_cache_never_reuses_rejected_or_absent_test_kills(tmp_path: Path) -> None:
    matrix = KillMatrix(tmp_path / "kills.sqlite")
    identity = compatibility_key(
        "source", "existing-tests", "cosmic-ray", "8.7.0", "operators", 0, 30
    )
    matrix.record(identity, "mutant", "testhash", "tests/test_f.py::test_f", accepted=False)
    assert matrix.lookup(identity, "mutant", {"testhash"}) is None
    matrix.record(identity, "mutant", "testhash", "tests/test_f.py::test_f", accepted=True)
    assert matrix.lookup(identity, "mutant", {"testhash"}) == "tests/test_f.py::test_f"
    assert matrix.lookup(identity, "mutant", {"anotherhash"}) is None
    changed = compatibility_key(
        "changed-source", "existing-tests", "cosmic-ray", "8.7.0", "operators", 0, 30
    )
    assert matrix.lookup(changed, "mutant", {"testhash"}) is None
    matrix.close()


def test_only_new_kills_count_and_equivalence_is_not_solved() -> None:
    assert marginal_kills(
        {"a": "KILLED", "b": "SURVIVED", "c": "SURVIVED"},
        {"a": "KILLED", "b": "TIMEOUT", "c": "ERROR"},
    ) == {"b"}
    assert suspected_equivalent(
        'def f():\n    "doc"\n    return 1 # comment\n', "def f():\n    return 1\n"
    )
    assert not suspected_equivalent("def f(x): return x + 0", "def f(x): return x")


def test_cache_identity_includes_execution_image_and_preserves_legacy_keys() -> None:
    import hashlib
    import json

    args = ["source", "tests", "cosmic-ray", "8.7.0", "operators", 0, 30]
    assert compatibility_key(*args) == hashlib.sha256(json.dumps(args).encode()).hexdigest()
    first = compatibility_key(*args, image_id="image-before")
    second = compatibility_key(*args, image_id="image-after")
    assert first != second
    assert first != compatibility_key(*args)
