"""Exercise the worker audit decisions without performing device mutations."""

import ast
import os
from pathlib import Path

import pytest

from testforge.exec import _worker


@pytest.fixture
def hook(tmp_path):
    tree = ast.parse(Path(_worker.__file__).read_text())
    main = next(
        node for node in tree.body if isinstance(node, ast.FunctionDef) and node.name == "main"
    )
    functions = [
        node
        for node in main.body
        if isinstance(node, ast.FunctionDef) and node.name in {"allowed", "audit"}
    ]
    namespace = dict(Path=Path, os=os, output=tmp_path / "output", blocked=[], Any=object)
    exec(compile(ast.Module(body=functions, type_ignores=[]), "<worker-audit>", "exec"), namespace)
    return namespace


def test_null_device_open_is_allowed(hook):
    hook["audit"]("open", (os.devnull, "w", os.O_WRONLY))
    assert hook["blocked"] == []


@pytest.mark.parametrize("event", ["os.chmod", "os.remove", "os.truncate"])
def test_null_device_mutations_are_blocked(hook, event):
    with pytest.raises(PermissionError):
        hook["audit"](event, (os.devnull, 0))
    assert hook["blocked"] == [os.devnull]


def test_other_device_write_is_blocked(hook):
    with pytest.raises(PermissionError):
        hook["audit"]("open", ("/dev/zero", "w", os.O_WRONLY))
