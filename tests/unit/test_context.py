from pathlib import Path

import pytest

from testforge.analysis.scanner import scan_repository
from testforge.core.config import load_settings
from testforge.gen.context import build_context


def test_context_keeps_order_and_never_includes_secret_inputs(tmp_path: Path) -> None:
    (tmp_path / "a.py").write_text(
        'PASSWORD = "do-not-send"\n'
        'def target(x: int):\n    """Return the doubled successor."""\n'
        "    y=x+1\n    z=y*2\n    return z\n\ndef caller():\n    return target(1)\n"
    )
    (tmp_path / "conftest.py").write_text(
        "import pytest\n@pytest.fixture\ndef sample():\n    return 1\n"
    )
    (tmp_path / ".env").write_text("API_KEY=never-read")
    (tmp_path / "secret.py").write_text("not valid python!")
    settings = load_settings()
    function = next(
        f for f in scan_repository(tmp_path, settings, {}) if f.qualified_name == "target"
    )
    context = build_context(tmp_path, function, settings)
    assert "never-read" not in context.text and "do-not-send" not in context.text
    assert context.text.index("FUNCTION SOURCE") < context.text.index("SIGNATURE")
    assert "sample" in context.fixture_names
    assert "target(1)" in context.text
    assert context.estimated_tokens <= settings.context_token_cap


def test_context_fails_if_required_function_cannot_fit(tmp_path: Path) -> None:
    (tmp_path / "a.py").write_text("def f():\n    a=1\n    b=2\n    return a+b\n")
    settings = load_settings().model_copy(update={"context_token_cap": 2})
    function = scan_repository(tmp_path, settings, {})[0]
    with pytest.raises(ValueError, match="context cap"):
        build_context(tmp_path, function, settings)


def test_repair_evidence_fits_before_large_optional_style_and_is_redacted(tmp_path):
    (tmp_path / "a.py").write_text("def f(x):\n    value = x + 1\n    return value\n")
    (tmp_path / "test_style.py").write_text(
        'def test_example():\n    """' + "style " * 1000 + '"""\n    assert True\n'
    )
    settings = load_settings().model_copy(update={"context_token_cap": 200})
    function = next(f for f in scan_repository(tmp_path, settings, {}) if f.qualified_name == "f")
    context = build_context(
        tmp_path, function, settings, "measured repair token-value", ("token-value",)
    )
    assert "measured repair" in context.text
    assert "token-value" not in context.text
    assert context.truncated
    assert context.estimated_tokens <= 200
