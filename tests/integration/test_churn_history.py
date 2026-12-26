from datetime import UTC, datetime
from pathlib import Path

from scripts.make_demo_repo import create_demo_repo
from testforge.analysis.churn import measure_churn
from testforge.analysis.scanner import scan_repository
from testforge.core.config import load_settings


def test_churn_uses_fixed_window_and_function_ranges(tmp_path: Path) -> None:
    root = tmp_path / "fixture"
    create_demo_repo(root, tmp_path / "fixture.tar.gz")
    settings = load_settings()
    functions = scan_repository(root, settings, {})
    result = measure_churn(root, functions, settings, datetime(2026, 10, 31, tzinfo=UTC))
    assert result.available and result.commits_in_window == 50
    hot = result.functions["demo/pricing.py::calculate_price"]
    stable = result.functions["demo/pricing.py::tax_amount"]
    assert hot.count > stable.count
    assert hot.scope == "function"
    assert hot.relative > 0
    late = measure_churn(root, functions, settings, datetime(2028, 1, 1, tzinfo=UTC))
    assert late.commits_in_window == 0
