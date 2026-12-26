from testforge.exec.autofix import autofix


def test_autofix_strips_fences_renames_test_and_adds_known_import() -> None:
    source = "Here is the code:\n```python\ndef boundary():\n    assert target(1)==2\n```\n"
    fixed = autofix(source, "from a import target")
    assert fixed.changed
    assert "def test_boundary" in fixed.code
    assert "from a import target" in fixed.code
    assert "assert target(1)==2" in fixed.code


def test_autofix_never_changes_assertions_or_guesses_syntax() -> None:
    source = "def test_a():\n    assert 1==999\n"
    assert autofix(source, "from a import target").code == source
    assert not autofix("def broken(:", "from a import target").changed


def test_autofix_preserves_future_import_and_does_not_import_fixture_parameter() -> None:
    fixed = autofix(
        "from __future__ import annotations\ndef test_a():\n    assert target(1)==2\n",
        "from a import target",
    )
    assert fixed.code.startswith("from __future__ import annotations\nfrom a import target\n")
    original = "def test_a(target):\n    assert target(1)==2\n"
    assert autofix(original, "from a import target").code == original


def test_exception_only_pytest_test_can_be_renamed() -> None:
    source = (
        "import pytest\ndef boundary():\n    with pytest.raises(ValueError):\n        target(0)\n"
    )
    fixed = autofix(source, "from a import target")
    assert "def test_boundary" in fixed.code
    assert "with pytest.raises(ValueError)" in fixed.code
