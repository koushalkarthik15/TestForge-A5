"""Source checks and explicitly approved synthetic fixture-history checks."""

import ast
import subprocess
import sys
from pathlib import Path

import pytest

from scripts.make_demo_repo import build_sources, create_demo_repo, write_sources


def test_demo_shape_and_required_examples() -> None:
    sources = build_sources()
    modules = {
        name: ast.parse(source)
        for name, source in sources.items()
        if name.startswith("demo/") and name != "demo/__init__.py"
    }
    assert len(modules) == 6
    functions = [
        node
        for tree in modules.values()
        for node in ast.walk(tree)
        if isinstance(node, ast.FunctionDef)
    ]
    assert 25 <= len(functions) <= 40
    names = {node.name for node in functions}
    assert {
        "calculate_price",
        "shipping_cost",
        "reorder_quantity",
        "identity",
        "fetch_status",
        "documented_absolute",
        "apply",
    } <= names
    assert "scripted" in sources["NOTE.txt"].lower()
    assert build_sources() == build_sources()


def test_demo_refuses_existing_destination(tmp_path: Path) -> None:
    with pytest.raises(FileExistsError):
        write_sources(tmp_path)


def test_demo_sources_pass_their_baseline_without_git(tmp_path: Path) -> None:
    target = tmp_path / "demo_repo"
    write_sources(target)
    assert not (target / ".git").exists()
    result = subprocess.run(
        [sys.executable, "-m", "pytest", "-q", "-p", "no:cacheprovider"],
        cwd=target,
        capture_output=True,
        text=True,
        timeout=30,
    )
    assert result.returncode == 0, result.stdout + result.stderr
    assert "12 passed" in result.stdout


def test_demo_history_and_archive_are_reproducible(tmp_path: Path) -> None:
    first = tmp_path / "first"
    second = tmp_path / "second"
    archive_a = tmp_path / "first.tar.gz"
    archive_b = tmp_path / "second.tar.gz"
    create_demo_repo(first, archive_a)
    create_demo_repo(second, archive_b)

    def git(repo: Path, *args: str) -> str:
        return subprocess.check_output(["git", "-C", str(repo), *args], text=True).strip()

    assert git(first, "rev-list", "--count", "HEAD") == "50"
    assert git(first, "rev-parse", "HEAD") == git(second, "rev-parse", "HEAD")
    assert archive_a.read_bytes() == archive_b.read_bytes()
    assert git(first, "status", "--porcelain") == ""
    history = git(first, "log", "--format=%aI")
    assert "2026-06-01" in history
    assert "2026-10-26" in history
