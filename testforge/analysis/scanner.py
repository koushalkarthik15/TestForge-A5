"""Static function index; never import target code or inspect secret files."""

import ast
import hashlib
from pathlib import Path
from textwrap import dedent

from radon.complexity import cc_visit  # type: ignore[import-untyped]

from testforge.core.base import Contract
from testforge.core.config import Settings
from testforge.core.reasons import ReasonCode


class FunctionRef(Contract):
    """Source identity and owned lines, with a fixed exclusion reason when ineligible."""

    function_id: str
    file_path: str
    qualified_name: str
    start_line: int
    end_line: int
    is_method: bool = False
    signature: str
    docstring: str | None
    source_hash: str
    statement_count: int
    complexity: int
    owned_lines: list[int]
    exclusion: ReasonCode | None = None
    source: str


def permitted_path(path: Path) -> bool:
    """Exclude environment, secrets, caches and symlinks before reading or copying."""
    return not any(
        part.startswith(".")
        or part in {"__pycache__", "node_modules", "venv"}
        or "secret" in part.lower()
        or part.lower().endswith(".pem")
        for part in path.parts
    )


def owned_nodes(node: ast.AST) -> list[ast.AST]:
    """Visit a function body without attributing nested function/class bodies to it."""
    nodes: list[ast.AST] = []
    for child in ast.iter_child_nodes(node):
        nodes.append(child)
        if not isinstance(child, ast.FunctionDef | ast.AsyncFunctionDef | ast.ClassDef):
            nodes.extend(owned_nodes(child))
    return nodes


def call_name(node: ast.AST) -> str:
    """Recover a dotted call name without evaluating it."""
    if isinstance(node, ast.Name):
        return node.id
    if isinstance(node, ast.Attribute):
        return f"{call_name(node.value)}.{node.attr}"
    return ""


def simple_class(node: ast.ClassDef) -> bool:
    """Apply D18's simple constructor policy conservatively for inherited classes."""
    if any(ast.unparse(base) != "object" for base in node.bases):
        return False
    init = next(
        (n for n in node.body if isinstance(n, ast.FunctionDef) and n.name == "__init__"), None
    )
    if init is None:
        return True
    args = init.args
    positional = (args.posonlyargs + args.args)[1:]
    required = positional[: max(0, len(positional) - len(args.defaults))]
    required += [a for a, d in zip(args.kwonlyargs, args.kw_defaults, strict=True) if d is None]
    simple = {"int", "str", "float", "bool", "list", "dict"}
    return not (args.vararg or args.kwarg) and all(
        a.annotation is not None and ast.unparse(a.annotation).split("[")[0] in simple
        for a in required
    )


def index_source(
    path: str, source: str, settings: Settings, patterns: dict[str, list[str]]
) -> list[FunctionRef]:
    """Index source and apply SKIP_* filters; callers supply the testability patterns."""
    tree = ast.parse(source, filename=path)
    lines = source.splitlines()
    aliases: dict[str, str] = {}
    for n in ast.walk(tree):
        if isinstance(n, ast.Import):
            aliases.update(
                {
                    a.asname or a.name.split(".")[0]: a.name if a.asname else a.name.split(".")[0]
                    for a in n.names
                }
            )
        elif isinstance(n, ast.ImportFrom):
            aliases.update({a.asname or a.name: f"{n.module}.{a.name}" for a in n.names})
    results: list[FunctionRef] = []

    def visit(container: ast.AST, prefix: str = "", parent: ast.ClassDef | None = None) -> None:
        for node in ast.iter_child_nodes(container):
            if isinstance(node, ast.ClassDef):
                visit(node, prefix + node.name + ".", node)
            elif isinstance(node, ast.FunctionDef | ast.AsyncFunctionDef):
                name = prefix + node.name
                children = owned_nodes(node)
                doc = ast.get_docstring(node)
                doc_node = node.body[0] if doc else None
                count = sum(isinstance(n, ast.stmt) and n is not doc_node for n in children)
                end = node.end_lineno or node.lineno
                owned = set(range(node.body[0].lineno, end + 1))
                for child in children:
                    if isinstance(child, ast.FunctionDef | ast.AsyncFunctionDef | ast.ClassDef):
                        owned.difference_update(
                            range(child.lineno, (child.end_lineno or child.lineno) + 1)
                        )
                if doc_node is not None:
                    owned.difference_update(
                        range(doc_node.lineno, (doc_node.end_lineno or doc_node.lineno) + 1)
                    )
                text = dedent("\n".join(lines[node.lineno - 1 : end]))
                blocks = cc_visit(text)
                complexity = next((b.complexity for b in blocks if b.name == node.name), 1)
                calls = []
                for child in children:
                    if isinstance(child, ast.Call):
                        dotted = call_name(child.func)
                        first, _, rest = dotted.partition(".")
                        calls.append(aliases.get(first, first) + ("." + rest if rest else ""))
                reason = None
                parts = Path(path).parts
                if (
                    "generated" in parts
                    or any(p in {"tests", "test"} for p in parts)
                    or Path(path).name.startswith("test_")
                    or Path(path).name == "conftest.py"
                ):
                    reason = ReasonCode.SKIP_TEST_CODE
                elif isinstance(node, ast.AsyncFunctionDef):
                    reason = ReasonCode.SKIP_ASYNC
                elif any(isinstance(n, ast.Global) for n in children):
                    reason = ReasonCode.SKIP_GLOBAL_STATE
                elif any(c.startswith(p) for c in calls for p in patterns.get("call_prefixes", [])):
                    reason = ReasonCode.SKIP_LOW_TESTABILITY
                elif (
                    parent is not None
                    and not simple_class(parent)
                    and not any(
                        isinstance(d, ast.Name) and d.id == "staticmethod"
                        for d in node.decorator_list
                    )
                ):
                    reason = ReasonCode.SKIP_COMPLEX_SETUP
                elif count < settings.min_statements:
                    reason = ReasonCode.SKIP_TRIVIAL
                results.append(
                    FunctionRef(
                        function_id=f"{path}::{name}",
                        file_path=path,
                        qualified_name=name,
                        start_line=node.lineno,
                        end_line=end,
                        is_method=parent is not None,
                        signature=(
                            f"{node.name}({ast.unparse(node.args)})"
                            + (f" -> {ast.unparse(node.returns)}" if node.returns else "")
                        ),
                        docstring=doc,
                        source_hash=hashlib.sha256(text.encode()).hexdigest(),
                        statement_count=count,
                        complexity=complexity,
                        owned_lines=sorted(owned),
                        exclusion=reason,
                        source=text,
                    )
                )
                visit(node, name + ".", None)
            else:
                visit(node, prefix, parent)

    visit(tree)
    return results


def scan_repository(
    root: Path, settings: Settings, patterns: dict[str, list[str]]
) -> list[FunctionRef]:
    """Index allowed Python files; do not follow symlink files or directories."""
    import os

    result = []
    for directory, dirs, files in os.walk(root, followlinks=False):
        folder = Path(directory)
        dirs[:] = sorted(
            d
            for d in dirs
            if not (folder / d).is_symlink() and permitted_path((folder / d).relative_to(root))
        )
        for name in sorted(files):
            path = folder / name
            relative = path.relative_to(root)
            if path.suffix == ".py" and not path.is_symlink() and permitted_path(relative):
                result.extend(
                    index_source(relative.as_posix(), path.read_text(), settings, patterns)
                )
    return result
