"""Read bounded Git history and map each commit's hunks to historical function ranges."""

import re
import subprocess
from datetime import datetime, timedelta
from pathlib import Path

from testforge.analysis.scanner import FunctionRef, index_source
from testforge.core.base import Contract
from testforge.core.config import Settings


class FunctionChurn(Contract):
    """Measured count and line-relative churn; file fallback is explicitly labelled."""

    count: int = 0
    relative: float = 0
    scope: str = "function"


class ChurnReport(Contract):
    """Availability and history size are separate from a measured zero churn."""

    available: bool
    commits_in_window: int
    functions: dict[str, FunctionChurn]


def changed_lines(patch: str) -> tuple[set[int], set[int]]:
    """Extract changed old/new line numbers from zero-context unified diff content."""
    old: set[int] = set()
    new: set[int] = set()
    left = right = 0
    for line in patch.splitlines():
        match = re.match(r"@@ -(\d+)(?:,\d+)? \+(\d+)(?:,\d+)? @@", line)
        if match:
            left, right = map(int, match.groups())
        elif line.startswith(("---", "+++", "diff ", "index ")):
            continue
        elif line.startswith("-"):
            old.add(left)
            left += 1
        elif line.startswith("+"):
            new.add(right)
            right += 1
        elif line.startswith(" "):
            left += 1
            right += 1
    return old, new


def measure_churn(
    root: Path, functions: list[FunctionRef], settings: Settings, as_of: datetime
) -> ChurnReport:
    """Map both sides of hunks; use file scope on unresolvable historic identities."""

    def git(*args: str) -> subprocess.CompletedProcess[str]:
        return subprocess.run(
            ["git", "-c", "core.hooksPath=/dev/null", "-C", str(root), *args],
            capture_output=True,
            text=True,
            timeout=30,
        )

    empty = {f.function_id: FunctionChurn() for f in functions}
    # A target inside another repository is not itself a Git repository with history.
    top = git("rev-parse", "--show-toplevel")
    if top.returncode or Path(top.stdout.strip()).resolve() != root.resolve():
        return ChurnReport(available=False, commits_in_window=0, functions=empty)
    history = git(
        "log",
        "--format=%H",
        f"--since={(as_of - timedelta(days=settings.churn_window_days)).isoformat()}",
        f"--until={as_of.isoformat()}",
    )
    if history.returncode:
        return ChurnReport(available=False, commits_in_window=0, functions=empty)
    commits = history.stdout.splitlines()
    by_file: dict[str, list[FunctionRef]] = {}
    for function in functions:
        by_file.setdefault(function.file_path, []).append(function)
    for path, refs in by_file.items():
        touched: dict[str, set[str]] = {f.function_id: set() for f in refs}
        lines_changed = {f.function_id: 0 for f in refs}
        fallback: set[str] = set()
        file_commits: set[str] = set()
        file_lines = 0
        for commit in commits:
            patch = git(
                "show",
                "--format=",
                "--no-ext-diff",
                "--no-textconv",
                "--no-renames",
                "--diff-merges=first-parent",
                "--unified=0",
                commit,
                "--",
                path,
            )
            if patch.returncode:
                raise RuntimeError("Git diff failed while measuring churn")
            old_lines, new_lines = changed_lines(patch.stdout)
            if not (old_lines or new_lines):
                continue
            file_commits.add(commit)
            file_lines += len(old_lines) + len(new_lines)
            mappings: list[dict[str, FunctionRef]] = []
            failed = False
            for revision in (commit + "^", commit):
                historical = git("show", f"{revision}:{path}")
                if historical.returncode:
                    mappings.append({})
                    continue
                try:
                    mappings.append(
                        {
                            f.qualified_name: f
                            for f in index_source(path, historical.stdout, settings, {})
                        }
                    )
                except (SyntaxError, ValueError):
                    mappings.append({})
                    failed = True
            for function in refs:
                old_ref = mappings[0].get(function.qualified_name)
                new_ref = mappings[1].get(function.qualified_name)
                if failed or (old_ref is None and new_ref is None):
                    fallback.add(function.function_id)
                    continue
                overlap = (
                    sum(
                        line in range(old_ref.start_line, old_ref.end_line + 1)
                        for line in old_lines
                    )
                    if old_ref
                    else 0
                )
                overlap += (
                    sum(
                        line in range(new_ref.start_line, new_ref.end_line + 1)
                        for line in new_lines
                    )
                    if new_ref
                    else 0
                )
                if overlap:
                    touched[function.function_id].add(commit)
                    lines_changed[function.function_id] += overlap
        for function in refs:
            identity = function.function_id
            use_file = identity in fallback
            empty[identity] = FunctionChurn(
                count=len(file_commits if use_file else touched[identity]),
                relative=(file_lines if use_file else lines_changed[identity])
                / max(1, function.end_line - function.start_line + 1),
                scope="file" if use_file else "function",
            )
    return ChurnReport(available=True, commits_in_window=len(commits), functions=empty)
