"""Import preflight follows ranked selection instead of unrelated fallback bindings."""

from testforge.analysis.pipeline import analyze
from testforge.core.config import load_settings


def test_preflight_uses_selected_function_before_shadowed_fallback(tmp_path):
    target = tmp_path / "target"
    target.mkdir()
    (target / "sample.py").write_text(
        "class Factory:\n    def __enter__(self):\n        return self\n"
        "Factory = lambda: None\n\ndef f(x):\n    value = x + 1\n"
        "    if value < 0:\n        value = 0\n    return value\n"
    )
    (target / "test_existing.py").write_text(
        "from sample import f\ndef test_existing():\n    assert f(1) == 2\n"
    )
    report = analyze(target, tmp_path / "run", load_settings(), trusted_dev=True, top_n=1)
    assert report["selected_function_ids"] == ["sample.py::f"]
    assert report["status"] == "analysis_complete"
    assert report["preflight"]["valid"] is True
