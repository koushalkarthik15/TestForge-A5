"""Conservative source-diff classification and reproducible group sampling."""

import ast
import difflib
import hashlib
from collections import Counter, defaultdict

from testforge.mutation.runner import GROUPS, Mutant


def classify(original: str, mutated: str, start: int, end: int) -> str | None:
    """Reject changes outside target and prohibited syntax; classify one AST edit."""
    try:
        before, after = ast.parse(original), ast.parse(mutated)
    except SyntaxError:
        return None
    bitwise = (ast.BitAnd, ast.BitOr, ast.BitXor, ast.LShift, ast.RShift, ast.Invert)
    if Counter(type(n).__name__ for n in ast.walk(before) if isinstance(n, bitwise)) != Counter(
        type(n).__name__ for n in ast.walk(after) if isinstance(n, bitwise)
    ):
        return None

    def string_literals(tree: ast.AST) -> list[str]:
        nodes = [
            node
            for node in ast.walk(tree)
            if isinstance(node, ast.Constant) and isinstance(node.value, (str, bytes))
        ]
        # Source order stays stable when an operator adds an AST nesting level.
        return [
            ast.dump(node)
            for node in sorted(nodes, key=lambda node: (node.lineno, node.col_offset))
        ]

    if string_literals(before) != string_literals(after):
        return None
    changed: set[int] = set()
    for tag, i, j, _k, _l in difflib.SequenceMatcher(
        None, original.splitlines(), mutated.splitlines(), autojunk=False
    ).get_opcodes():
        if tag != "equal":
            changed.update(range(i + 1, max(j, i + 1) + 1))
    if not changed or not changed <= set(range(start, end + 1)):
        return None
    logging_names = {"log", "logger", "logging"}
    logging_functions: set[str] = set()
    for node in ast.walk(before):
        if isinstance(node, ast.Import):
            logging_names.update(
                alias.asname or alias.name for alias in node.names if alias.name == "logging"
            )
        if isinstance(node, ast.ImportFrom) and node.module == "logging":
            logging_functions.update(alias.asname or alias.name for alias in node.names)
    protected: set[int] = set()
    for node in ast.walk(before):
        # Literal edits are excluded above. Other edits on their lines remain eligible.
        forbidden = (
            isinstance(node, ast.Call)
            and isinstance(node.func, ast.Name)
            and node.func.id in logging_functions
        )
        forbidden |= (
            isinstance(node, ast.Call)
            and isinstance(node.func, ast.Attribute)
            and (
                node.func.attr
                in {
                    "debug",
                    "info",
                    "warning",
                    "warn",
                    "error",
                    "exception",
                    "critical",
                    "fatal",
                    "log",
                }
                or isinstance(node.func.value, ast.Name)
                and node.func.value.id in logging_names
            )
        )
        if forbidden and hasattr(node, "lineno"):
            protected.update(
                range(node.lineno, (getattr(node, "end_lineno", None) or node.lineno) + 1)
            )
        annotations: list[ast.AST] = []
        if isinstance(node, ast.arg) and node.annotation:
            annotations.append(node.annotation)
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)) and node.returns:
            annotations.append(node.returns)
        if isinstance(node, ast.AnnAssign):
            annotations.append(node.annotation)
        for annotation in annotations:
            protected.update(
                range(
                    int(getattr(annotation, "lineno", 0) or 0),
                    (
                        getattr(annotation, "end_lineno", None)
                        or int(getattr(annotation, "lineno", 0) or 0)
                    )
                    + 1,
                )
            )
    if changed & protected:
        return None

    def numeric_literal(node: ast.AST) -> bool:
        if not isinstance(node, (ast.Constant, ast.UnaryOp, ast.BinOp)):
            return False
        try:
            return type(ast.literal_eval(node)) in (int, float, complex)
        except (ValueError, TypeError):
            return False

    def compare(a: ast.AST, b: ast.AST) -> str | None:
        if ast.dump(a) == ast.dump(b):
            return None
        if numeric_literal(a) and numeric_literal(b):
            return "numeric"
        if isinstance(a, ast.cmpop) and isinstance(b, ast.cmpop):
            return "comparison"
        if isinstance(a, ast.operator) and isinstance(b, ast.operator):
            return "arithmetic"
        if isinstance(a, ast.boolop) and isinstance(b, ast.boolop):
            return "boolean"
        if (
            isinstance(a, ast.UnaryOp)
            and isinstance(a.op, ast.Not)
            and ast.dump(a.operand) == ast.dump(b)
        ):
            return "negation"
        if (
            isinstance(b, ast.UnaryOp)
            and isinstance(b.op, ast.Not)
            and ast.dump(b.operand) == ast.dump(a)
        ):
            return "negation"
        if isinstance(a, ast.Constant) and isinstance(b, ast.Constant):
            if type(a.value) in (int, float, complex) and type(b.value) in (int, float, complex):
                return "numeric"
        if type(a) is not type(b):
            return "return" if isinstance(a, ast.Return) and isinstance(b, ast.Return) else None
        differences: list[tuple[object, object]] = []
        for field, value in ast.iter_fields(a):
            other = getattr(b, field)
            if value != other:
                if isinstance(value, ast.AST) and isinstance(other, ast.AST):
                    if ast.dump(value) != ast.dump(other):
                        differences.append((value, other))
                elif isinstance(value, list) and isinstance(other, list):
                    if len(value) != len(other):
                        return None
                    differences.extend(
                        (x, y)
                        for x, y in zip(value, other, strict=True)
                        if isinstance(x, ast.AST)
                        and isinstance(y, ast.AST)
                        and ast.dump(x) != ast.dump(y)
                    )
                else:
                    differences.append((value, other))
        if len(differences) == 1:
            x, y = differences[0]
            group = compare(x, y) if isinstance(x, ast.AST) and isinstance(y, ast.AST) else None
            if group:
                if group == "negation" and isinstance(a, ast.Return):
                    return "return"
                return group
            if isinstance(a, ast.Return) and isinstance(b, ast.Return):
                return "return"
        return None

    return compare(before, after)


def sample(mutants: list[Mutant], cap: int, seed: int, function_id: str) -> list[Mutant]:
    """Deduplicate then represent each supported group using stable digest ordering."""
    if cap < 1:
        raise ValueError("Mutation cap must be positive")
    groups: dict[str, list[Mutant]] = defaultdict(list)
    for mutant in {m.mutant_key: m for m in mutants}.values():
        groups[mutant.group].append(mutant)
    if len(groups) > cap:
        raise ValueError("Cap cannot represent every supported group")

    def order(m: Mutant) -> str:
        return hashlib.sha256(f"{seed}:{function_id}:{m.mutant_key}".encode()).hexdigest()

    chosen = [sorted(groups[group], key=order)[0] for group in GROUPS if group in groups]
    keys = {m.mutant_key for m in chosen}
    remainder = sorted(
        (m for values in groups.values() for m in values if m.mutant_key not in keys), key=order
    )
    return chosen + remainder[: max(0, cap - len(chosen))]
