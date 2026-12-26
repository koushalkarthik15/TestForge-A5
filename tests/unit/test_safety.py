import pytest

from testforge.core.reasons import ReasonCode
from testforge.exec.safety_gate import check_safety


@pytest.mark.parametrize(
    "source",
    [
        "import subprocess as sp",
        "from urllib import request",
        'from os import system as run\nrun("bad")',
        'import os as x\nx.unlink("bad")',
        'eval("1+1")',
        'from builtins import exec as run\nrun("bad")',
    ],
)
def test_safety_blocks_configured_imports_and_aliased_calls(source: str) -> None:
    result = check_safety(source)
    assert result.blocked and result.reason == ReasonCode.SAFETY_BLOCK


def test_write_mode_warning_does_not_block() -> None:
    result = check_safety('def test_a(tmp_path):\n    open(tmp_path / "a", mode="w")\n')
    assert not result.blocked
    assert result.reason == ReasonCode.SAFETY_WARN
    assert result.warnings


def test_syntax_is_invalid_and_read_only_open_does_not_warn() -> None:
    assert not check_safety("def !").parses
    assert not check_safety('open("a", "r")').warnings
