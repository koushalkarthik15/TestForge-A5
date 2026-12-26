"""Only TestForge’s injected first-line exception counts as a killed canary."""

import json

import pytest

from testforge.mutation.runner import canary_normalize


def output_for(path: str, message: str) -> str:
    return "\n".join(
        [
            "TESTFORGE_REPORT="
            + json.dumps({"collection_errors": [{"path": path, "message": message}]}),
            "TESTFORGE_PYTEST_EXIT=4",
        ]
    )


def test_import_time_execution_of_injected_error_kills_canary() -> None:
    output = output_for("/work/repo/src/cachetools/_cached.py", "RuntimeError: TESTFORGE_CANARY")

    assert canary_normalize(output, False, "docker-exit=4", "src/cachetools/_cached.py") == (
        "KILLED",
        1,
    )


@pytest.mark.parametrize(
    ("path", "message"),
    [
        ("/work/repo/src/other.py", "RuntimeError: TESTFORGE_CANARY"),
        ("/work/repo/src/cachetools/_cached.py", "RuntimeError: different error"),
    ],
)
def test_unrelated_collection_errors_remain_errors(path: str, message: str) -> None:
    assert canary_normalize(
        output_for(path, message), False, "docker-exit=4", "src/cachetools/_cached.py"
    ) == ("ERROR", 4)


def test_non_collection_mutant_errors_keep_normal_classification() -> None:
    assert canary_normalize(
        "TESTFORGE_PYTEST_EXIT=4", False, "docker-exit=4", "src/cachetools/_cached.py"
    ) == ("ERROR", 4)
