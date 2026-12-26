from pathlib import Path

import pytest

from testforge.analysis.risk import RawRisk, percentile_ranks, rank_functions
from testforge.analysis.scanner import index_source, scan_repository
from testforge.core.config import load_settings
from testforge.core.reasons import ReasonCode


def test_index_owns_nested_statements_and_keeps_signature() -> None:
    source = '''def outer(x: int = 1) -> int:
    """Outer contract."""
    def inner(y):
        if y:
            return 2
        return 0
    value = inner(x)
    return value
'''
    functions = index_source("pkg/a.py", source, load_settings(), {})
    outer, inner = functions
    assert outer.function_id == "pkg/a.py::outer"
    assert inner.function_id == "pkg/a.py::outer.inner"
    assert outer.docstring == "Outer contract."
    assert "x: int=1" in outer.signature.replace(" = ", "=")
    assert 5 not in outer.owned_lines
    assert outer.statement_count == 3
    assert inner.complexity == 2


def test_eligibility_filters_aliases_methods_and_async() -> None:
    source = """import requests as rq
async def async_task():
    a = 1
    b = 2
    return a + b

def remote():
    response = rq.get("https://example.invalid")
    value = response.text
    return value

def global_task():
    global counter
    counter = 1
    return counter

class Complex:
    def __init__(self, connection):
        self.connection = connection
    def process(self):
        x = 1
        y = 2
        return x + y

class Simple:
    def __init__(self, count: int = 1):
        self.count = count
    def process(self):
        x = self.count
        y = 2
        return x + y
"""
    functions = {
        f.qualified_name: f
        for f in index_source("a.py", source, load_settings(), {"call_prefixes": ["requests."]})
    }
    assert functions["async_task"].exclusion == ReasonCode.SKIP_ASYNC
    assert functions["remote"].exclusion == ReasonCode.SKIP_LOW_TESTABILITY
    assert functions["global_task"].exclusion == ReasonCode.SKIP_GLOBAL_STATE
    assert functions["Complex.process"].exclusion == ReasonCode.SKIP_COMPLEX_SETUP
    assert functions["Simple.process"].exclusion is None


def test_scanner_never_follows_symlinks_or_reads_secret_files(tmp_path: Path) -> None:
    (tmp_path / "safe.py").write_text("def f():\n    a=1\n    b=2\n    return a+b\n")
    (tmp_path / "secret.py").write_text("invalid Python!")
    (tmp_path / "external.py").symlink_to("/etc/passwd")
    (tmp_path / ".env").write_text("not Python")
    functions = scan_repository(tmp_path, load_settings(), {})
    assert [f.function_id for f in functions] == ["safe.py::f"]


def test_test_files_are_indexed_but_excluded() -> None:
    f = index_source(
        "generated/test_a.py",
        "def test_a():\n    a=1\n    b=2\n    assert a<b\n",
        load_settings(),
        {},
    )[0]
    assert f.exclusion == ReasonCode.SKIP_TEST_CODE


def test_percentiles_average_ties_and_handle_singleton() -> None:
    assert percentile_ranks([0, 0, 10]) == [0.25, 0.25, 1.0]
    assert percentile_ranks([8]) == [0.5]
    assert percentile_ranks([]) == []


def test_r0_drops_churn_for_low_history_and_orders_ties() -> None:
    raw = [
        RawRisk(
            function_id="b", churn_count=100, relative_churn=10, complexity=1, coverage_gap=0.5
        ),
        RawRisk(function_id="a", churn_count=0, relative_churn=0, complexity=1, coverage_gap=0.5),
    ]
    ranked = rank_functions(raw, commits_in_window=19, settings=load_settings())
    assert [r.function_id for r in ranked] == ["a", "b"]
    assert all(r.low_history and r.risk == 0.5 for r in ranked)
    ranked = rank_functions(raw, commits_in_window=20, settings=load_settings())
    assert ranked[0].function_id == "b"
    assert ranked[0].risk == pytest.approx(2 / 3)


def test_import_name_test_mapping_is_an_explicit_fallback(tmp_path: Path) -> None:
    from testforge.analysis.baseline import infer_test_map

    (tmp_path / "pkg").mkdir()
    source = "def f(x):\n    y=x+1\n    z=y*2\n    return z\n"
    (tmp_path / "pkg/a.py").write_text(source)
    (tmp_path / "tests").mkdir()
    (tmp_path / "tests/test_a.py").write_text(
        "from pkg.a import f as target\n\ndef test_alias():\n    assert target(1)==4\n"
    )
    functions = index_source("pkg/a.py", source, load_settings(), {})
    assert infer_test_map(tmp_path, functions)["pkg/a.py::f"] == ["tests/test_a.py::test_alias"]


@pytest.mark.parametrize("gap", [-0.1, 1.1, float("nan")])
def test_invalid_risk_input_is_rejected(gap: float) -> None:
    from pydantic import ValidationError

    with pytest.raises(ValidationError):
        RawRisk(function_id="a", churn_count=0, relative_churn=0, complexity=1, coverage_gap=gap)


def test_packaged_testability_patterns_match_authoritative_config() -> None:
    assert Path("config/testability_patterns.yaml").read_bytes() == (
        Path("testforge/analysis/testability_patterns.yaml").read_bytes()
    )
