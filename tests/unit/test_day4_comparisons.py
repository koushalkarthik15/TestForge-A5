"""Evaluation eligibility requires measured, compatible provenance."""

from testforge.eval.comparisons import comparison_key, group_comparisons


def row(method: str = "TF") -> dict:
    return dict(
        method=method,
        target_revision="rev",
        target_files_hash="source-snapshot",
        function_ids=["f"],
        backend="cosmic-ray",
        backend_version="8.7.0",
        operator_policy_hash="policy",
        mutant_keys=["m"],
        selection_policy="covering-generated-module-full-v1",
        provider="groq",
        model="model",
        parameters={"temperature": 0.2},
        budgets={"tokens": 1000},
        repeat_index=0,
        execution_mode="isolated",
        image_id="sha256:image",
        generation_policy_hash="generation-policy",
    )


def test_methods_share_a_group_but_backends_policies_and_budgets_do_not() -> None:
    original = row()
    assert comparison_key(original) == comparison_key(row("B"))
    for field, value in [
        ("backend", "mutmut"),
        ("target_files_hash", "changed-working-tree"),
        ("image_id", "sha256:other-image"),
        ("operator_policy_hash", "old"),
        ("generation_policy_hash", "older-generation"),
        ("budgets", {"tokens": 2000}),
        ("execution_mode", "dev"),
    ]:
        other = {**original, field: value}
        assert comparison_key(other) != comparison_key(original)


def test_missing_provenance_never_creates_a_comparison_group() -> None:
    missing = row()
    missing.pop("operator_policy_hash")
    result = group_comparisons([row("A"), row(), missing])
    assert len(result["groups"]) == 1
    assert len(result["groups"][0]["rows"]) == 2
    assert result["excluded"][0]["reason"] == "missing_comparison_provenance"


def test_list_order_does_not_change_identity_and_duplicates_are_rejected() -> None:
    left = {**row(), "function_ids": ["a", "b"], "mutant_keys": ["m2", "m1"]}
    right = {**row(), "function_ids": ["b", "a"], "mutant_keys": ["m1", "m2"]}
    assert comparison_key(left) == comparison_key(right)
    assert comparison_key({**row(), "mutant_keys": ["m", "m"]}) is None
