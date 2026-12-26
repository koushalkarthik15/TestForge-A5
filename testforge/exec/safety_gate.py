"""Spec 5.7.1 AST lint only; this does not make generated code secure."""

import ast

from pydantic import Field

from testforge.analysis.scanner import call_name
from testforge.core.base import Contract
from testforge.core.reasons import ReasonCode


class SafetyResult(Contract):
    """Syntax, blocked operations and non-blocking SAFETY_WARN details."""

    parses: bool = True
    blocked: bool = False
    reason: ReasonCode | None = None
    violations: list[str] = Field(default_factory=list)
    warnings: list[str] = Field(default_factory=list)


def check_safety(source: str) -> SafetyResult:
    """Return SAFETY_BLOCK/SAFETY_WARN or FAIL_SYNTAX; preserve the spec safety lists."""
    try:
        tree = ast.parse(source)
    except SyntaxError as error:
        return SafetyResult(
            parses=False,
            blocked=True,
            reason=ReasonCode.FAIL_SYNTAX,
            violations=[f"Syntax error on line {error.lineno}"],
        )
    banned_imports = {
        "subprocess",
        "socket",
        "ctypes",
        "requests",
        "urllib.request",
        "http.client",
        "ftplib",
        "smtplib",
    }
    banned_calls = {
        "os.system",
        "os.popen",
        "os.remove",
        "os.unlink",
        "os.rmdir",
        "shutil.rmtree",
        "eval",
        "exec",
        "__import__",
    }
    aliases: dict[str, str] = {}
    violations, warnings = [], []
    for node in ast.walk(tree):
        imports = []
        if isinstance(node, ast.Import):
            for alias in node.names:
                imports.append(alias.name)
                aliases[alias.asname or alias.name.split(".")[0]] = (
                    alias.name if alias.asname else alias.name.split(".")[0]
                )
        elif isinstance(node, ast.ImportFrom):
            for alias in node.names:
                name = f"{node.module}.{alias.name}"
                imports.append(name)
                aliases[alias.asname or alias.name] = name
        for name in imports:
            if any(name == banned or name.startswith(banned + ".") for banned in banned_imports):
                violations.append(f"Blocked import {name} on line {getattr(node, 'lineno', 0)}")
    for node in ast.walk(tree):
        if not isinstance(node, ast.Call):
            continue
        name = call_name(node.func)
        head, _, tail = name.partition(".")
        resolved = aliases.get(head, head) + ("." + tail if tail else "")
        if resolved.startswith("builtins."):
            resolved = resolved.removeprefix("builtins.")
        if resolved in banned_calls:
            violations.append(f"Blocked call {resolved} on line {node.lineno}")
        if resolved == "open":
            mode = node.args[1] if len(node.args) > 1 else None
            mode = next((k.value for k in node.keywords if k.arg == "mode"), mode)
            if (
                isinstance(mode, ast.Constant)
                and isinstance(mode.value, str)
                and any(char in mode.value for char in "wax+")
            ):
                warnings.append(f"Write-mode open on line {node.lineno}")
    return SafetyResult(
        blocked=bool(violations),
        violations=violations,
        warnings=warnings,
        reason=ReasonCode.SAFETY_BLOCK
        if violations
        else ReasonCode.SAFETY_WARN
        if warnings
        else None,
    )
