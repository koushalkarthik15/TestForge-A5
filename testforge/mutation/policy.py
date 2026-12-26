"""Pure iteration decisions; none of these constitute a final target-met verdict."""

import ast
from collections.abc import Mapping

from testforge.core.reasons import ReasonCode


def early_stop(n: int, run: int, killed: int, tau: float, error_seen: bool) -> ReasonCode | None:
    """Use approved lower/upper bounds only when the function has no ERROR."""
    if not 0 <= killed <= run <= n or not 0 <= tau <= 1:
        raise ValueError("Invalid mutation decision counts or threshold")
    if not n or error_seen:
        return None
    if killed / n >= tau:
        return ReasonCode.STOP_MUTATION_TARGET_MET
    if (killed + n - run) / n < tau:
        return ReasonCode.STOP_MUTATION_TARGET_IMPOSSIBLE
    return None


def marginal_kills(before: Mapping[str, str], after: Mapping[str, str]) -> set[str]:
    """Count newly detected mutants, not existing kills or collection errors."""
    detected = {"KILLED", "TIMEOUT"}
    return {
        key
        for key, status in after.items()
        if key in before and before[key] not in detected and status in detected
    }


def suspected_equivalent(original: str, mutated: str) -> bool:
    """Only syntactic identity after doc/comment stripping; no semantic solver."""

    def normalized(source: str) -> str:
        tree = ast.parse(source)
        for node in ast.walk(tree):
            if isinstance(node, (ast.Module, ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
                if (
                    node.body
                    and isinstance(node.body[0], ast.Expr)
                    and isinstance(node.body[0].value, ast.Constant)
                    and isinstance(node.body[0].value.value, str)
                ):
                    node.body.pop(0)
        return ast.dump(tree, include_attributes=False)

    return normalized(original) == normalized(mutated)
