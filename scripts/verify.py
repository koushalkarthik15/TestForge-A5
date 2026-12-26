"""Run local offline checks; exit immediately on failure."""

import os
import subprocess
import sys
from pathlib import Path


def main() -> None:
    """Run lint, formatting, types, all tests and synthetic golden replay."""
    root = Path(__file__).resolve().parents[1]
    commands = [
        ["ruff", "check", "."],
        ["ruff", "format", "--check", "."],
        ["mypy", "testforge", "scripts"],
        ["pytest", "-q", "tests/unit", "tests/integration", "tests/mutation"],
        ["pytest", "-q", "tests/golden"],
    ]
    for command in commands:
        subprocess.run(
            [sys.executable, "-m", *command],
            cwd=root,
            check=True,
            env={
                **os.environ,
                "PYTEST_DISABLE_PLUGIN_AUTOLOAD": "1",
                "LANGCHAIN_TRACING_V2": "false",
                "LANGSMITH_TRACING": "false",
            },
        )


if __name__ == "__main__":
    main()
