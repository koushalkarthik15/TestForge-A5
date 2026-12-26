"""Bounded viewer checks over stored evidence, independent of target execution."""

import json
import os
import shlex
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Any
from urllib.error import HTTPError
from urllib.parse import quote, urlsplit
from urllib.request import HTTPRedirectHandler, ProxyHandler, Request, build_opener


def _origin(value: str) -> str:
    try:
        parsed = urlsplit(value)
        valid = (
            parsed.scheme == "http"
            and parsed.hostname in {"localhost", "127.0.0.1", "::1"}
            and parsed.username is None
            and parsed.password is None
            and parsed.path in {"", "/"}
            and not parsed.query
            and not parsed.fragment
            and (parsed.port is None or 1 <= parsed.port <= 65535)
        )
    except ValueError:
        valid = False
    if not valid:
        raise ValueError("Viewer URLs must be HTTP loopback origins without credentials or paths")
    return value.rstrip("/")


@dataclass(frozen=True)
class Viewer:
    dashboard: str
    api: str

    @classmethod
    def from_environment(cls, values: Mapping[str, str] | None = None) -> "Viewer":
        environment = os.environ if values is None else values
        return cls(
            _origin(environment.get("TESTFORGE_DASHBOARD_URL", "http://127.0.0.1:3000")),
            _origin(environment.get("TESTFORGE_API_URL", "http://127.0.0.1:8000")),
        )


class _NoRedirect(HTTPRedirectHandler):
    def redirect_request(
        self, req: Request, fp: Any, code: int, msg: str, headers: Any, newurl: str
    ) -> None:
        raise HTTPError(req.full_url, code, "Viewer redirect refused", headers, fp)


def read_view(url: str) -> bytes:
    """Ignore proxy environment and refuse redirects; only checked loopback origins enter."""
    opener = build_opener(ProxyHandler({}), _NoRedirect())
    with opener.open(url, timeout=3) as response:
        body = bytes(response.read(1024 * 1024 + 1))
    if len(body) > 1024 * 1024:
        raise ValueError("Viewer response exceeds the availability-check limit")
    return body


def completion_lines(
    report: dict[str, Any],
    directory: Path,
    viewer: Viewer,
    *,
    read: Callable[[str], bytes] = read_view,
) -> list[str]:
    """Format persisted identity; viewer failure never changes pipeline outcome."""
    identity = report.get("run_id")
    if not isinstance(identity, str) or not identity:
        return []
    path = f"/runs/{quote(identity, safe='')}"
    run_url = viewer.dashboard + path
    warning = ""
    try:
        for origin, prefix in [(viewer.api, ""), (viewer.dashboard, "/api")]:
            envelope = json.loads(read(origin + prefix + path + "/metrics"))
            if (
                not isinstance(envelope, dict)
                or envelope.get("schema_v") != 1
                or envelope.get("available") is not True
                or envelope.get("run_id") != identity
                or envelope.get("run_directory") != str(directory.resolve())
            ):
                raise ValueError("Viewer API does not resolve this run and evidence directory")
        if b"<html" not in read(run_url).lower():
            raise ValueError("Dashboard did not return an HTML result page")
    except (OSError, ValueError, TypeError):
        warning = (
            "Viewer unavailable or mismatched: check API/UI startup, results root and ports. "
            "Changing TESTFORGE_API_PORT requires rebuilding the dashboard."
        )
    lines = [
        f"Run ID: {identity}",
        f"{'Results URL (not verified)' if warning else 'View results'}: {run_url}",
    ]
    for state in report.get("functions", []):
        function = state.get("function_id")
        if isinstance(function, str):
            lines.append(
                f"Function{' (not verified)' if warning else ''}: "
                f"{run_url}/functions/{quote(function, safe='')}"
            )
    if warning:
        api_port = urlsplit(viewer.api).port or 80
        ui_port = urlsplit(viewer.dashboard).port or 80
        lines.extend(
            [
                warning,
                f"API: testforge serve --runs {shlex.quote(str(directory.resolve().parent))} "
                f"--port {api_port}",
                f"UI setup (TestForge checkout): TESTFORGE_API_PORT={api_port} "
                "npm --prefix dashboard run build",
                f"UI: npm --prefix dashboard run start -- --port {ui_port}",
                "Open the results URL after startup; "
                f"evidence is retained at {directory.resolve()}.",
            ]
        )
    return lines
