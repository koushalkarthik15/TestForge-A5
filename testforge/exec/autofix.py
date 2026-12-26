"""Only the four mechanical edits allowed by spec 5.9.2; no assertion repair."""

import ast
import re
from textwrap import dedent

from testforge.analysis.scanner import call_name
from testforge.core.base import Contract


class AutofixResult(Contract):
    code: str
    changed: bool
    changes: list[str]


def autofix(source: str, known_import: str) -> AutofixResult:
    """Strip fences, restore their indentation, rename tests and add a referenced known import."""
    code = source
    changes = []
    fenced = re.search(r"```(?:python|py)?\s*\n(.*?)\n\s*```", source, re.DOTALL)
    if fenced:
        code = dedent(fenced.group(1)).strip() + "\n"
        changes.append("removed surrounding fenced prose/indentation")
    try:
        tree = ast.parse(code)
    except SyntaxError:
        return AutofixResult(code=source, changed=False, changes=[])
    functions = [n for n in tree.body if isinstance(n, ast.FunctionDef)]
    if functions and not any(n.name.startswith("test_") for n in functions):
        # Rename only top-level functions containing assertions; leave helper functions alone.
        for node in functions:
            if any(
                isinstance(n, ast.Assert)
                or (isinstance(n, ast.Call) and call_name(n.func).endswith(".raises"))
                for n in ast.walk(node)
            ):
                code = re.sub(
                    rf"(?m)^(\s*def\s+){re.escape(node.name)}(?=\s*\()",
                    rf"\1test_{node.name}",
                    code,
                )
                changes.append("renamed assertion-bearing function")
    try:
        import_node = ast.parse(known_import).body[0]
    except SyntaxError:
        return AutofixResult(code=source, changed=False, changes=[])
    if isinstance(import_node, ast.ImportFrom) and len(import_node.names) == 1:
        symbol = import_node.names[0].asname or import_node.names[0].name
        bound = {
            n.id for n in ast.walk(tree) if isinstance(n, ast.Name) and isinstance(n.ctx, ast.Store)
        }
        bound.update(
            a.asname or a.name
            for n in ast.walk(tree)
            if isinstance(n, ast.ImportFrom | ast.Import)
            for a in n.names
        )
        bound.update(n.arg for n in ast.walk(tree) if isinstance(n, ast.arg))
        bound.update(
            n.name for n in ast.walk(tree) if isinstance(n, ast.FunctionDef | ast.ClassDef)
        )
        used = {
            n.id for n in ast.walk(tree) if isinstance(n, ast.Name) and isinstance(n.ctx, ast.Load)
        }
        if symbol in used and symbol not in bound:
            position = max(
                (
                    n.end_lineno or n.lineno
                    for n in tree.body
                    if (isinstance(n, ast.ImportFrom) and n.module == "__future__")
                    or (
                        n is tree.body[0]
                        and isinstance(n, ast.Expr)
                        and isinstance(n.value, ast.Constant)
                        and isinstance(n.value.value, str)
                    )
                ),
                default=0,
            )
            lines = code.splitlines(keepends=True)
            lines.insert(position, known_import + "\n")
            code = "".join(lines)
            changes.append("added known target import")
    return AutofixResult(code=code, changed=code != source, changes=changes)
