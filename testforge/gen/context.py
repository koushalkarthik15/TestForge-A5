"""Deterministic bounded context; never import a target or read excluded inputs."""

import ast
import hashlib
import math
from pathlib import Path

from pydantic import Field

from testforge.analysis.scanner import FunctionRef, call_name, scan_repository
from testforge.core.base import Contract
from testforge.core.config import Settings
from testforge.gen.redaction import redact


class PromptContext(Contract):
    text: str
    sha256: str
    estimated_tokens: int
    import_path: str
    import_statement: str
    fixture_names: list[str] = Field(default_factory=list)
    call_sites: list[str] = Field(default_factory=list)
    truncated: bool = False


def build_context(
    root: Path,
    function: FunctionRef,
    settings: Settings,
    feedback: str = "",
    credentials: tuple[str, ...] = (),
) -> PromptContext:
    """Assemble spec-ordered context, failing rather than dropping essential function evidence."""
    module_parts = Path(function.file_path).with_suffix("").parts
    if module_parts[0] == "src":
        module_parts = module_parts[1:]
    if module_parts[-1] == "__init__":
        module_parts = module_parts[:-1]
    module = ".".join(module_parts)
    statement = f"from {module} import {function.qualified_name.split('.')[0]}"
    module_source = (root / function.file_path).read_text()
    tree = ast.parse(module_source)
    imports = [ast.unparse(n) for n in tree.body if isinstance(n, ast.Import | ast.ImportFrom)]
    core = (
        f"FUNCTION SOURCE\n{function.source}\n\nSIGNATURE\n{function.signature}\n"
        f"DOCSTRING\n{function.docstring or '(none)'}\n\nIMPORTS AND PATH\n"
        + "\n".join(imports)
        + f"\nImport path: {module}.{function.qualified_name}\n{statement}\n"
    )
    if function.is_method:
        cls = next(
            (
                n
                for n in ast.walk(tree)
                if isinstance(n, ast.ClassDef) and n.name == function.qualified_name.split(".")[-2]
            ),
            None,
        )
        if cls is not None:
            core += f"CLASS SETUP\n{ast.get_source_segment(module_source, cls)}\n"
    core = redact(core, credentials)

    def count(text: str) -> int:
        return math.ceil(len(text) / 4)

    if count(core) > settings.context_token_cap:
        raise ValueError("Required function exceeds context cap")
    all_functions = scan_repository(root, settings, {})
    paths = sorted({f.file_path for f in all_functions})
    calls: list[tuple[int, str]] = []
    fixtures: list[str] = []
    test_examples = []
    for path in paths:
        source = (root / path).read_text()
        parsed = ast.parse(source)
        for node in ast.walk(parsed):
            if (
                isinstance(node, ast.Call)
                and call_name(node.func).split(".")[-1] == function.qualified_name.split(".")[-1]
            ):
                text = ast.get_source_segment(source, node) or ast.unparse(node)
                calls.append((len(text), f"{path}:{node.lineno}\n{text}"))
            if isinstance(node, ast.FunctionDef) and Path(path).name == "conftest.py":
                if any(
                    call_name(d.func if isinstance(d, ast.Call) else d).endswith("fixture")
                    for d in node.decorator_list
                ):
                    fixtures.append(node.name)
            if (
                isinstance(node, ast.FunctionDef)
                and node.name.startswith("test_")
                and "generated" not in Path(path).parts
            ):
                priority = 0 if Path(function.file_path).stem in Path(path).stem else 1
                test_examples.append(
                    (priority, path, node.lineno, ast.get_source_segment(source, node) or "")
                )
    selected_calls = [text for _, text in sorted(set(calls))[:3]]
    optional = []
    if feedback:
        optional.append("REPAIR EVIDENCE\n" + feedback)
    if selected_calls:
        optional.append("CALL SITES\n" + "\n".join(selected_calls))
    if test_examples:
        optional.append("STYLE EXAMPLE\n" + sorted(test_examples)[0][3])
    optional.append("AVAILABLE FIXTURES\n" + ", ".join(sorted(set(fixtures))))
    text = core
    truncated = False
    for section in optional:
        section = redact(section, credentials)
        if count(text + "\n" + section) > settings.context_token_cap:
            truncated = True
            break
        text += "\n" + section
    if feedback and "REPAIR EVIDENCE\n" not in text:
        raise ValueError("Repair evidence cannot fit context cap")
    return PromptContext(
        text=text,
        sha256=hashlib.sha256(text.encode()).hexdigest(),
        estimated_tokens=count(text),
        import_path=f"{module}.{function.qualified_name}",
        import_statement=statement,
        fixture_names=sorted(set(fixtures)),
        call_sites=selected_calls if "CALL SITES\n" in text else [],
        truncated=truncated,
    )
