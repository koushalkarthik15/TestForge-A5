"""Compatibility grouping only; mutation measurements never rank backends."""

import hashlib
import json
from typing import Any

_FIELDS = (
    "target_revision",
    "target_files_hash",
    "function_ids",
    "backend",
    "backend_version",
    "operator_policy_hash",
    "mutant_keys",
    "selection_policy",
    "provider",
    "model",
    "parameters",
    "budgets",
    "repeat_index",
    "execution_mode",
    "image_id",
    "generation_policy_hash",
)


def comparison_key(row: dict[str, Any]) -> str | None:
    """Missing provenance is ineligible, not a shared 'unknown' experiment."""
    if any(field not in row or row[field] is None for field in _FIELDS):
        return None
    if row["execution_mode"] != "isolated":
        return None
    if any(
        not isinstance(row[f], str) or not row[f].strip()
        for f in (
            "target_revision",
            "target_files_hash",
            "generation_policy_hash",
            "backend",
            "backend_version",
            "operator_policy_hash",
            "selection_policy",
            "provider",
            "model",
            "image_id",
        )
    ):
        return None
    if type(row["repeat_index"]) is not int or row["repeat_index"] < 0:
        return None
    if not isinstance(row["parameters"], dict) or not isinstance(row["budgets"], dict):
        return None
    identity = {field: row[field] for field in _FIELDS}
    for field in ("function_ids", "mutant_keys"):
        values = identity[field]
        if (
            not isinstance(values, list)
            or not values
            or any(not isinstance(value, str) or not value for value in values)
        ):
            return None
        if len(values) != len(set(values)):
            return None
        identity[field] = sorted(values)
    try:
        encoded = json.dumps(identity, sort_keys=True, separators=(",", ":"), allow_nan=False)
    except (TypeError, ValueError):
        return None
    return hashlib.sha256(encoded.encode()).hexdigest()


def group_comparisons(rows: list[dict[str, Any]]) -> dict[str, Any]:
    """Keep separate experiment identities and disclose incomplete method sets."""
    groups: dict[str, list[dict[str, Any]]] = {}
    excluded = []
    for row in rows:
        key = comparison_key(row)
        if key is None:
            excluded.append(
                {"method": row.get("method"), "reason": "missing_comparison_provenance"}
            )
        elif row.get("method") not in {"A", "B", "C", "TF", "TF-R"}:
            excluded.append({"method": row.get("method"), "reason": "unsupported_method"})
        else:
            groups.setdefault(key, []).append(row)
    return {
        "groups": [
            dict(
                key=key,
                rows=group,
                methods=sorted({row["method"] for row in group}),
                complete={row["method"] for row in group} >= {"A", "B", "C", "TF"},
            )
            for key, group in sorted(groups.items())
        ],
        "excluded": excluded,
        "scope": "selected-tests-only; mutation is a proxy",
    }
