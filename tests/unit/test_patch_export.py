import subprocess
from pathlib import Path

import pytest

from testforge.store.patches import new_file_patch


@pytest.mark.parametrize(
    "source", ["def test_a():\n    assert True\n", "def test_a():\n    assert True"]
)
def test_new_file_patch_applies_and_preserves_exact_source(tmp_path: Path, source: str) -> None:
    patch = new_file_patch("generated/test_a.py", source)
    result = subprocess.run(
        ["git", "apply", "-"], cwd=tmp_path, input=patch, capture_output=True, text=True
    )
    assert result.returncode == 0, result.stderr
    assert (tmp_path / "generated/test_a.py").read_text() == source


def test_patch_refuses_paths_outside_generated() -> None:
    with pytest.raises(ValueError):
        new_file_patch("../test_existing.py", "pass")
