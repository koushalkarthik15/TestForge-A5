"""Actual Docker execution must collect coverage and protect copied/original source."""

import os
from pathlib import Path

import pytest

from testforge.core.config import load_settings
from testforge.exec.isolated import IsolatedExecutor
from testforge.exec.validity import validate_candidate

pytestmark = pytest.mark.skipif(
    os.environ.get("TESTFORGE_DOCKER_TESTS") != "1", reason="requires Docker image"
)


def test_isolated_candidate_validity_and_contexts(tmp_path: Path) -> None:
    target = tmp_path / "target"
    target.mkdir()
    (target / "sample.py").write_text(
        "def f(x):\n    if x > 0:\n        return x+1\n    return 0\n"
    )
    executor = IsolatedExecutor(tmp_path / "execution")
    result = validate_candidate(
        target,
        "from sample import f\ndef test_f():\n    assert f(1)==2\n",
        "test_f.py",
        load_settings(),
        executor=executor,
    )
    assert result.valid and len(result.executions) == 3
    assert all(
        row.mode == "docker isolated" and row.protected_unchanged for row in result.executions
    )
    assert result.executions[0].coverage["files"]["sample.py"]["executed_branches"]
    assert not (target / "generated").exists()


def test_native_child_tampering_invalidates_isolated_run(tmp_path: Path) -> None:
    target = tmp_path / "target"
    target.mkdir()
    original = "def f():\n    return 1\n"
    (target / "sample.py").write_text(original)
    (target / "test_bad.py").write_text(
        "import subprocess\ndef test_bad():\n"
        '    subprocess.run(["python", "-c", '
        "\"from pathlib import Path; Path('sample.py').write_text('changed')\"], check=True)\n"
    )
    executor = IsolatedExecutor(tmp_path / "execution")
    with pytest.raises(RuntimeError, match="INVALID: copied source/test files changed"):
        executor(target, ["test_bad.py"], 30, settings=load_settings())
    assert (target / "sample.py").read_text() == original
