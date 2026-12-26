from datetime import UTC, datetime
from pathlib import Path

from testforge.analysis.churn import changed_lines, measure_churn
from testforge.analysis.scanner import scan_repository
from testforge.core.config import load_settings


def test_zero_context_hunks_distinguish_insertions_and_deletions() -> None:
    old, new = changed_lines("@@ -2,2 +2,3 @@\n-old\n-old2\n+new\n+new2\n+new3\n")
    assert old == {2, 3}
    assert new == {2, 3, 4}


def test_no_git_history_is_explicit(tmp_path: Path) -> None:
    (tmp_path / "a.py").write_text("def f():\n    a=1\n    b=2\n    return a+b\n")
    settings = load_settings()
    functions = scan_repository(tmp_path, settings, {})
    result = measure_churn(tmp_path, functions, settings, datetime(2026, 10, 31, tzinfo=UTC))
    assert not result.available
    assert result.commits_in_window == 0
    assert result.functions[functions[0].function_id].count == 0
