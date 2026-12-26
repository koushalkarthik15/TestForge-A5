"""Trusted package acquisition inside a bounded container, with no target mounted."""

import json
import subprocess
import sys
from pathlib import Path

payload = json.load(sys.stdin)
work = Path("/work")
(work / "wheels").mkdir()
(work / "requirements.txt").write_text("\n".join(payload["requirements"]) + "\n")
(work / "constraints.txt").write_text("\n".join(payload["constraints"]) + "\n")
if payload["requirements"]:
    command = [
        sys.executable,
        "-m",
        "pip",
        "--isolated",
        "--disable-pip-version-check",
        "download",
        "--quiet",
        "--no-cache-dir",
        "--only-binary=:all:",
        "--index-url",
        "https://pypi.org/simple",
        "--dest",
        "/work/wheels",
        "--constraint",
        "/work/constraints.txt",
        "--requirement",
        "/work/requirements.txt",
    ]
    # Keep remote server text out of host logs and report a bounded result instead.
    completed = subprocess.run(command, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    sys.exit(completed.returncode)
