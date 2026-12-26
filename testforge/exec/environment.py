"""Measure a certified image without mounting or executing target repository code."""

import json
import subprocess
from typing import Any
from uuid import uuid4

from testforge.core.config import Settings


def inspect_runtime(image: str, settings: Settings) -> dict[str, Any]:
    """One bounded networkless metadata probe with cleanup on interruption."""
    name = "testforge-readiness-" + uuid4().hex
    script = (
        "import importlib.metadata,json,platform,subprocess,sys; "
        "from packaging.markers import default_environment; "
        "print(json.dumps({'python':platform.python_version(),"
        "'packages':{d.metadata['Name']:d.version for d in importlib.metadata.distributions()},"
        "'marker_environment':default_environment(),"
        "'dependency_check':subprocess.run([sys.executable,'-m','pip','--isolated','check'],"
        "stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL).returncode}))"
    )
    command = [
        "docker",
        "run",
        "--rm",
        "--name",
        name,
        "--network",
        "none",
        "--read-only",
        "--memory",
        f"{settings.sandbox_memory_mb}m",
        "--cpus",
        "1",
        "--pids-limit",
        "64",
        "--cap-drop",
        "ALL",
        "--security-opt",
        "no-new-privileges",
        "--entrypoint",
        "python",
        image,
        "-c",
        script,
    ]
    try:
        result = subprocess.run(command, check=True, capture_output=True, text=True, timeout=30)
    except BaseException:
        try:
            subprocess.run(
                ["docker", "rm", "--force", name],
                check=False,
                capture_output=True,
                timeout=10,
            )
        except (OSError, subprocess.SubprocessError):
            pass
        raise
    try:
        runtime = json.loads(result.stdout)
        if not isinstance(runtime, dict) or not isinstance(runtime["python"], str):
            raise ValueError
        if not isinstance(runtime["packages"], dict):
            raise ValueError
        if not isinstance(runtime["marker_environment"], dict):
            raise ValueError
    except (ValueError, KeyError, TypeError):
        raise ValueError("Execution image returned invalid runtime metadata") from None
    return runtime
