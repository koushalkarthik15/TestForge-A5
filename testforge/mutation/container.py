"""One warm networkless container with an isolated copy per function."""

import hashlib
import io
import json
import os
import selectors
import signal
import subprocess
import tarfile
import tempfile
import time
import uuid
from pathlib import Path
from types import TracebackType

from testforge.analysis.scanner import permitted_path
from testforge.core.config import Settings
from testforge.mutation.runner import BACKEND_VERSIONS, Execution

IMAGE = "testforge-mutation:cosmic-ray-warning-provenance-v1"


def image_for_backend(backend: str) -> str:
    if backend not in BACKEND_VERSIONS:
        raise ValueError(f"Unknown mutation backend: {backend}")
    return IMAGE if backend == "cosmic-ray" else "testforge-mutation:optional-warning-provenance-v1"


def protected_hashes(root: Path) -> dict[str, str]:
    """Hash permitted original files without inspecting environment/secret files."""
    return {
        str(p.relative_to(root)): hashlib.sha256(p.read_bytes()).hexdigest()
        for p in sorted(root.rglob("*"))
        if p.is_file() and not p.is_symlink() and permitted_path(p.relative_to(root))
    }


class WarmContainer:
    """Fail closed on Docker errors; do not fall back to host execution."""

    def __init__(
        self, target: Path, settings: Settings, artifacts: Path, *, image: str | None = None
    ) -> None:
        self.target = target.resolve()
        if not self.target.is_dir():
            raise ValueError("Target repository must exist")
        self.settings = settings
        self.artifacts = artifacts.resolve()
        if self.artifacts == self.target or self.target in self.artifacts.parents:
            raise ValueError("Mutation artifacts must be outside the target")
        self.name = "testforge-mutation-" + uuid.uuid4().hex
        self.before = protected_hashes(self.target)
        self.image_id = ""
        self.image = image or image_for_backend(settings.mutation_backend)
        self.active = False

    def docker(self, *args: str, timeout: float = 30) -> str:
        """Invoke Docker with bounded infrastructure time; never invoke a shell."""
        try:
            return subprocess.run(
                ["docker", *args], check=True, text=True, capture_output=True, timeout=timeout
            ).stdout
        except subprocess.CalledProcessError as error:
            raise RuntimeError("Docker operation failed: " + error.stderr.strip()) from error

    def __enter__(self) -> "WarmContainer":
        self.artifacts.mkdir(parents=True, exist_ok=False)
        self.image_id = self.docker("image", "inspect", "--format", "{{.Id}}", self.image).strip()
        try:
            self.docker(
                "run",
                "-d",
                "--name",
                self.name,
                "--network",
                "none",
                "--read-only",
                "--memory",
                f"{self.settings.sandbox_memory_mb}m",
                "--cpus",
                "1",
                "--pids-limit",
                "256",
                "--cap-drop",
                "ALL",
                "--security-opt",
                "no-new-privileges",
                "--tmpfs",
                f"/work:rw,uid=10001,gid=10001,size={self.settings.sandbox_memory_mb}m",
                "--tmpfs",
                "/tmp:rw,uid=10001,gid=10001,size=64m",
                self.image,
            )
            self.active = True
            inspection = json.loads(self.docker("inspect", self.name))[0]
            (self.artifacts / "sandbox.json").write_text(
                json.dumps(
                    {
                        "image_id": inspection["Image"],
                        "user": inspection["Config"]["User"],
                        "network": inspection["HostConfig"]["NetworkMode"],
                        "read_only": inspection["HostConfig"]["ReadonlyRootfs"],
                        "memory": inspection["HostConfig"]["Memory"],
                        "nano_cpus": inspection["HostConfig"]["NanoCpus"],
                        "pids_limit": inspection["HostConfig"]["PidsLimit"],
                        "cap_drop": inspection["HostConfig"]["CapDrop"],
                    },
                    indent=2,
                )
            )
            with tempfile.TemporaryDirectory(prefix="testforge-mutation-") as directory:
                copy = Path(directory) / "repo"
                copy.mkdir()
                for relative in self.before:
                    dest = copy / relative
                    dest.parent.mkdir(parents=True, exist_ok=True)
                    dest.write_bytes((self.target / relative).read_bytes())
                for entry in [copy, *copy.rglob("*")]:
                    entry.chmod(0o777 if entry.is_dir() else 0o666)
                stream = io.BytesIO()
                with tarfile.open(fileobj=stream, mode="w") as archive:
                    archive.add(copy, arcname="repo")
                subprocess.run(
                    [
                        "docker",
                        "exec",
                        "-i",
                        self.name,
                        "python",
                        "-c",
                        "import sys,tarfile; tarfile.open(fileobj=sys.stdin.buffer,"
                        "mode='r|').extractall('/work',filter='data')",
                    ],
                    input=stream.getvalue(),
                    check=True,
                    capture_output=True,
                    timeout=30,
                )
            self.write(
                "/work/runtime.json",
                self.docker(
                    "exec",
                    self.name,
                    "python",
                    "-c",
                    "import importlib.metadata,json,sys; print(json.dumps({"
                    "'python':sys.version,'packages':{d.metadata['Name']:d.version "
                    "for d in importlib.metadata.distributions()}}))",
                ),
            )
            runtime = json.loads(self.read("/work/runtime.json"))
            if runtime["packages"].get("cosmic_ray") != "8.7.0":
                raise RuntimeError("Mutation image does not contain approved Cosmic Ray 8.7.0")
            if (
                self.settings.mutation_backend == "mutmut"
                and runtime["packages"].get("mutmut") != "3.8.1"
            ):
                raise RuntimeError("Mutation image does not contain pinned mutmut 3.8.1")
            self.save("/work/runtime.json", "runtime.json")
            return self
        except BaseException:
            self.close()
            raise

    def write(self, path: str, text: str) -> None:
        """Write data into the disposable container without shell interpolation."""
        subprocess.run(
            [
                "docker",
                "exec",
                "-i",
                self.name,
                "python",
                "-c",
                "import pathlib,sys; pathlib.Path(sys.argv[1]).write_text(sys.stdin.read())",
                path,
            ],
            input=text,
            text=True,
            check=True,
            capture_output=True,
            timeout=30,
        )

    def read(self, path: str) -> str:
        """Read a workspace artifact."""
        return self.docker(
            "exec",
            self.name,
            "python",
            "-c",
            "import pathlib,sys; p=pathlib.Path(sys.argv[1]); "
            "assert p.stat().st_size <= int(sys.argv[2]), 'Artifact exceeds output limit'; "
            "print(p.read_text(),end='')",
            path,
            str(self.settings.sandbox_output_mb * 1024 * 1024),
        )

    def save(self, path: str, name: str) -> None:
        """Copy an artifact before the ephemeral workspace is deleted."""
        data = subprocess.run(
            [
                "docker",
                "exec",
                self.name,
                "python",
                "-c",
                "import pathlib,sys; p=pathlib.Path(sys.argv[1]); "
                "assert p.stat().st_size <= int(sys.argv[2]), 'Artifact exceeds output limit'; "
                "sys.stdout.buffer.write(p.read_bytes())",
                path,
                str(self.settings.sandbox_output_mb * 1024 * 1024),
            ],
            check=True,
            capture_output=True,
            timeout=30,
        ).stdout
        (self.artifacts / name).write_bytes(data)

    def kill_work(self) -> None:
        """Kill all work in this exclusive container, including detached process groups."""
        self.docker(
            "exec",
            self.name,
            "python",
            "-c",
            "import os,signal; me=os.getpid(); "
            "\nfor n in os.listdir('/proc'):\n"
            " if n.isdigit() and int(n)>1 and int(n)!=me:\n"
            "  try: os.kill(int(n),signal.SIGKILL)\n"
            "  except ProcessLookupError: pass",
        )

    def execute(self, args: list[str], timeout_s: float) -> Execution:
        """Bound both execution time and streamed output on the host."""
        started = time.monotonic()
        cap = self.settings.sandbox_output_mb * 1024 * 1024
        proc = subprocess.Popen(
            ["docker", "exec", "--workdir", "/work/repo", self.name, *args],
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            start_new_session=True,
        )
        assert proc.stdout is not None
        output = bytearray()
        timed_out = False
        output_limited = False
        try:
            with selectors.DefaultSelector() as selector:
                selector.register(proc.stdout, selectors.EVENT_READ)
                while True:
                    remaining = timeout_s - (time.monotonic() - started)
                    if remaining <= 0:
                        timed_out = True
                        break
                    if not selector.select(timeout=min(remaining, 0.05)):
                        continue
                    chunk = os.read(proc.stdout.fileno(), 65536)
                    if not chunk:
                        break
                    if len(output) + len(chunk) > cap:
                        output_limited = True
                        break
                    output.extend(chunk)
            if timed_out or output_limited:
                self.kill_work()
                if proc.poll() is None:
                    os.killpg(proc.pid, signal.SIGKILL)
            try:
                proc.wait(timeout=max(0.01, timeout_s - (time.monotonic() - started)))
            except subprocess.TimeoutExpired:
                timed_out = True
                self.kill_work()
                if proc.poll() is None:
                    os.killpg(proc.pid, signal.SIGKILL)
                proc.wait()
        finally:
            proc.stdout.close()
            if proc.poll() is None:
                self.kill_work()
                os.killpg(proc.pid, signal.SIGKILL)
                proc.wait()
        if output_limited:
            # Never leave a plausible final wrapper marker on truncated evidence.
            data = "TESTFORGE_OUTPUT_LIMIT"
        else:
            data = output.decode(errors="replace")
        return Execution(
            output=data,
            timed_out=timed_out,
            duration_s=time.monotonic() - started,
            native_status="output-limit" if output_limited else f"docker-exit={proc.returncode}",
        )

    def close(self) -> None:
        """Delete the disposable copy and verify original bytes even on errors."""
        if self.active:
            self.docker("rm", "--force", self.name)
            self.active = False
        after = protected_hashes(self.target)
        (self.artifacts / "original-hashes.json").write_text(
            json.dumps(
                {
                    "before": self.before,
                    "after": after,
                    "unchanged": self.before == after,
                    "image_id": self.image_id,
                },
                indent=2,
            )
        )
        if after != self.before:
            raise RuntimeError("INVALID: original source/test hashes changed")

    def __exit__(
        self,
        kind: type[BaseException] | None,
        error: BaseException | None,
        traceback: TracebackType | None,
    ) -> None:
        self.close()
