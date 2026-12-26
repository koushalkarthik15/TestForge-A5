"""Deterministic mutation rules, independent of Docker and native labels."""

from testforge.mutation.operators import classify, sample
from testforge.mutation.runner import Mutant, normalize
from testforge.mutation.scoring import score
from testforge.mutation.selection import select_tests


def mutant(index: int, group: str = "numeric") -> Mutant:
    return Mutant.create(
        "sample.py",
        "core/NumberReplacer",
        index,
        2,
        2,
        group,
        "def f():\n    return 1\n",
        f"def f():\n    return {index + 2}\n",
    )


def test_raw_equivalence_and_na() -> None:
    result = score(["KILLED", "TIMEOUT", "SURVIVED", "SUSPECTED_EQUIVALENT", "ERROR"])
    assert result.raw == 0.5
    assert result.adjusted == 2 / 3
    assert result.errors == 1
    assert score(["ERROR", "NOT_COVERED"]).raw is None
    partial = score(["KILLED", "UNRUN"])
    assert partial.raw is None
    assert (partial.lower, partial.upper) == (0.5, 1.0)


def test_wrapper_exit_overrides_native_kill() -> None:
    assert normalize("TESTFORGE_PYTEST_EXIT=2\n", False, "killed")[0] == "ERROR"
    assert normalize("TESTFORGE_PYTEST_EXIT=0\n", False, "killed")[0] == "SURVIVED"
    assert normalize("timeout", True, "killed")[0] == "TIMEOUT"
    assert normalize("timeout", False, "TestOutcome.KILLED")[0] == "TIMEOUT"
    assert normalize("no marker", False, "killed")[0] == "ERROR"
    assert normalize("TESTFORGE_PYTEST_EXIT=1\n", False, "survived")[0] == "KILLED"


def test_classification_rejects_prohibited_and_outside_changes() -> None:
    original = 'def f(x: int):\n    """doc"""\n    log.info(1)\n    return x + 1\n'
    assert classify(original, original.replace('"""doc"""', '"""bad"""'), 1, 4) is None
    assert classify(original, original.replace("log.info(1)", "log.info(2)"), 1, 4) is None
    assert classify(original, original.replace("x: int", "x: str"), 1, 4) is None
    assert classify(original, original.replace("+ 1", "- 1"), 1, 4) == "arithmetic"
    assert classify(original, original.replace("+ 1", "+ 2"), 1, 4) == "numeric"
    assert classify(original, original + "other = 2\n", 1, 4) is None


def test_sampling_deduplicates_and_represents_groups() -> None:
    values = [mutant(i, "numeric" if i % 2 else "arithmetic") for i in range(60)]
    chosen = sample(values + values, 30, 4, "sample.py::f")
    assert len(chosen) == 30
    assert {m.group for m in chosen} == {"numeric", "arithmetic"}
    assert [m.mutant_key for m in chosen] == [
        m.mutant_key for m in sample(list(reversed(values)), 30, 4, "sample.py::f")
    ]


def test_selection_prefers_covering_then_module_then_full() -> None:
    all_tests = ["tests/test_f.py::test_a", "tests/test_g.py::test_b"]
    assert select_tests(all_tests, [all_tests[0]], ["generated/test_x.py::test_x"], []) == (
        all_tests[0],
        "generated/test_x.py::test_x",
    )
    assert select_tests(all_tests, [], [], ["tests/test_f.py"]) == (all_tests[0],)
    assert select_tests(all_tests, [], [], []) == tuple(all_tests)


def test_backend_enablement_requires_matching_contracts_and_image(tmp_path) -> None:
    import json

    from testforge.mutation.registry import BackendRegistry, implementation_fingerprint

    path = tmp_path / "receipt.json"
    registry = BackendRegistry(path)
    assert not registry.enabled("cosmic-ray", "8.7.0", "sha256:tested")
    data = dict(
        backend="cosmic-ray",
        version="8.7.0",
        image_id="sha256:tested",
        implementation_fingerprint=implementation_fingerprint(),
        contracts={str(i): "passed" for i in range(1, 9)},
        evidence="contracts.log",
    )
    path.write_text(json.dumps(data))
    assert registry.enabled("cosmic-ray", "8.7.0", "sha256:tested")
    assert not registry.enabled("cosmic-ray", "8.7.0", "sha256:other")
    data["contracts"]["7"] = "failed"
    path.write_text(json.dumps(data))
    assert not registry.enabled("cosmic-ray", "8.7.0", "sha256:tested")


def test_all_six_allowed_groups_and_string_introduction() -> None:
    examples = [
        ("return x >= 1", "return x > 1", "comparison"),
        ("return x + 1", "return x - 1", "arithmetic"),
        ("return x and y", "return x or y", "boolean"),
        ("if not x: return 1", "if x: return 1", "negation"),
        ("return 1", "return 2", "numeric"),
        ("return True", "return False", "return"),
    ]
    for before, after, group in examples:
        assert (
            classify("def f(x,y):\n    " + before + "\n", "def f(x,y):\n    " + after + "\n", 1, 2)
            == group
        )
    assert classify("def f():\n    return 1\n", "def f():\n    return 'new'\n", 1, 2) is None


def test_mutant_key_uses_changed_snippets() -> None:
    first = Mutant.create(
        "a.py",
        "native/one",
        0,
        2,
        2,
        "numeric",
        "def f():\n    return 1\n\ndef g():\n    return 10\n",
        "def f():\n    return 2\n\ndef g():\n    return 10\n",
    )
    second = Mutant.create(
        "a.py",
        "native/two",
        7,
        2,
        2,
        "numeric",
        "def f():\n    return 1\n\ndef g():\n    return 20\n",
        "def f():\n    return 2\n\ndef g():\n    return 20\n",
    )
    assert first.mutant_key == second.mutant_key


def test_logging_import_aliases_and_deprecated_warn_are_protected() -> None:
    for imports, call in [
        ("from logging import info as report", "report(1)"),
        ("import logging as logger", "logger.warn(1)"),
    ]:
        before = imports + "\ndef f():\n    " + call + "\n    return 1\n"
        assert classify(before, before.replace(call, call.replace("1", "2")), 2, 4) is None


def test_bitwise_substitutions_are_not_arithmetic_or_return_mutations() -> None:
    for expression in ["x | 1", "x & 1", "x ^ 1", "x << 1", "x >> 1"]:
        assert (
            classify(
                "def f(x):\n    return x + 1\n", "def f(x):\n    return " + expression + "\n", 1, 2
            )
            is None
        )
    assert classify("def f(x):\n    return -x\n", "def f(x):\n    return ~x\n", 1, 2) is None


def test_signed_numeric_literal_replacements_remain_in_numeric_group() -> None:
    for before, after in [("0", "-1"), ("-1", "0"), ("1", "-1")]:
        original = "def f():\n    result = " + before + "\n    return result\n"
        mutated = "def f():\n    result = " + after + "\n    return result\n"
        assert classify(original, mutated, 1, 3) == "numeric"


def test_operator_changes_on_unchanged_string_lines_remain_eligible() -> None:
    cases = [
        ('assert value == "python-slugify"', 'assert value != "python-slugify"', "comparison"),
        ('assert value == b"Name"', 'assert value != b"Name"', "comparison"),
        ('return value == "a" and flag', 'return value == "a" or flag', "boolean"),
    ]
    for before, after, group in cases:
        assert (
            classify(
                "def f(value, flag):\n    " + before + "\n",
                "def f(value, flag):\n    " + after + "\n",
                1,
                2,
            )
            == group
        )
    assert classify('def f():\n    return "old"\n', 'def f():\n    return "new"\n', 1, 2) is None
    assert (
        classify(
            'def f():\n    """old"""\n    return 1\n',
            'def f():\n    """new"""\n    return 1\n',
            1,
            3,
        )
        is None
    )


def test_native_string_comparison_rows_reach_seeded_cap() -> None:
    source = 'def check_metadata(value):\n    assert value == "Name"\n'
    rows = [
        {
            "operator": "core/ReplaceComparisonOperator_Eq_NotEq",
            "occurrence": 0,
            "start": 2,
            "end": 2,
            "mutated": source.replace(" == ", " != "),
        }
    ]
    candidates = []
    for row in rows:
        group = classify(source, row["mutated"], 1, 2)
        if group:
            candidates.append(
                Mutant.create(
                    "sample.py",
                    row["operator"],
                    row["occurrence"],
                    row["start"],
                    row["end"],
                    group,
                    source,
                    row["mutated"],
                )
            )
    selected = sample(candidates, 30, 0, "sample.py::check_metadata")
    assert len(selected) == 1
    assert selected[0].group == "comparison"


def test_negation_preserves_source_order_of_string_literals() -> None:
    original = 'def f(value):\n    assert value == "a"\n    assert value != "b"\n'
    mutated = original.replace("assert value ==", "assert not value ==", 1)
    assert classify(original, mutated, 1, 3) == "negation"
    assert (
        classify('def f():\n    return ("a", "b")\n', 'def f():\n    return ("b", "a")\n', 1, 2)
        is None
    )
