"""Versioned first-order AST mutations with source-preserving replacements."""

import ast
import copy
from pathlib import PurePosixPath
from typing import cast

from testforge.mutation.backends.source import SourceRunner
from testforge.mutation.operators import classify


def mutations(source: str) -> list[dict[str, object]]:
    """Enumerate allowed single edits without importing or executing target code."""
    tree = ast.parse(source)
    lines = source.encode().splitlines(keepends=True)
    rows: list[dict[str, object]] = []
    pairs: dict[type[ast.AST], type[ast.AST]] = {
        ast.Add: ast.Sub,
        ast.Sub: ast.Add,
        ast.Mult: ast.Div,
        ast.Div: ast.Mult,
        ast.FloorDiv: ast.Mod,
        ast.Mod: ast.FloorDiv,
        ast.Eq: ast.NotEq,
        ast.NotEq: ast.Eq,
        ast.Lt: ast.LtE,
        ast.LtE: ast.Lt,
        ast.Gt: ast.GtE,
        ast.GtE: ast.Gt,
        ast.Is: ast.IsNot,
        ast.IsNot: ast.Is,
        ast.In: ast.NotIn,
        ast.NotIn: ast.In,
        ast.And: ast.Or,
        ast.Or: ast.And,
    }
    function_nodes = {
        id(node)
        for owner in ast.walk(tree)
        if isinstance(owner, ast.FunctionDef)
        for node in ast.walk(owner)
    }
    for node in ast.walk(tree):
        if id(node) not in function_nodes:
            continue
        replacements: list[ast.AST] = []
        if isinstance(node, (ast.BinOp, ast.BoolOp, ast.AugAssign)) and type(node.op) in pairs:
            changed = copy.deepcopy(node)
            changed.op = cast(ast.operator | ast.boolop, pairs[type(node.op)]())
            replacements.append(changed)
        if isinstance(node, ast.Compare):
            for index, operator in enumerate(node.ops):
                if type(operator) in pairs:
                    changed_compare = copy.deepcopy(node)
                    changed_compare.ops[index] = cast(ast.cmpop, pairs[type(operator)]())
                    replacements.append(changed_compare)
        if isinstance(node, ast.UnaryOp) and isinstance(node.op, ast.Not):
            replacements.append(node.operand)
        if (
            isinstance(node, ast.Constant)
            and isinstance(node.value, (int, float, complex))
            and not isinstance(node.value, bool)
        ):
            replacements.append(ast.Constant(value=node.value + 1))
        if isinstance(node, ast.Return) and node.value is not None:
            replacements.append(ast.Return(value=ast.UnaryOp(op=ast.Not(), operand=node.value)))
        for replacement in replacements:
            assert isinstance(node, (ast.expr, ast.stmt))
            first, last = node.lineno, node.end_lineno or node.lineno
            begin = sum(map(len, lines[: first - 1])) + node.col_offset
            finish = sum(map(len, lines[: last - 1])) + (node.end_col_offset or 0)
            mutated = (
                source.encode()[:begin]
                + ast.unparse(replacement).encode()
                + source.encode()[finish:]
            ).decode()
            if classify(source, mutated, 1, len(lines)):
                rows.append(
                    dict(
                        operator=type(node).__name__,
                        occurrence=len(rows),
                        start=first,
                        end=last,
                        mutated=mutated,
                    )
                )
    return rows


class Inhouse(SourceRunner):
    name = "inhouse"
    version = "1.0.0"

    def discover(
        self, file: str, *, line_range: tuple[int, int] | None = None
    ) -> list[dict[str, object]]:
        path = PurePosixPath(file)
        if path.is_absolute() or ".." in path.parts or path.suffix != ".py":
            raise ValueError("Expected a relative Python source file")
        self.file = file
        rows = mutations(self.sandbox.read("/work/repo/" + file))
        self.save_discovery(rows)
        return rows
