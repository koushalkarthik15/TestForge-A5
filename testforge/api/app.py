"""Loopback API over persisted evidence; one bounded background run at a time."""

import sqlite3
import threading
from pathlib import Path
from typing import Any, Literal
from uuid import uuid4

from fastapi import BackgroundTasks, FastAPI, HTTPException, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from pydantic import BaseModel, ConfigDict, Field
from starlette.exceptions import HTTPException as StarletteHTTPException

from testforge.api.replay_backends import recording_directory, replay_options
from testforge.core.config import Settings, load_settings
from testforge.store.queries import RunQueries, catalog


class ApiError(BaseModel):
    code: str
    message: str
    details: list[dict[str, Any]] | None = None


class ViewResponse(BaseModel):
    schema_v: Literal[1] = 1
    run_id: str | None = None
    run_directory: str | None = None
    available: bool = True
    data: Any = None
    error: ApiError | None = None

    def model_post_init(self, context: Any) -> None:
        if not self.available and self.error is None:
            self.error = ApiError(
                code="EVIDENCE_UNAVAILABLE",
                message="This evidence was not recorded for the stored run.",
            )


class RunRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    target: str
    function_ids: list[str] = Field(min_length=1)
    method: Literal["TF", "TF-R"] = "TF"
    provider: Literal["groq", "gemini"] = "groq"
    model: str | None = Field(default=None, min_length=1)
    sample_index: int = Field(default=0, ge=0)
    mutation_backend: Literal["cosmic-ray", "mutmut", "inhouse"] | None = None


class StartResponse(BaseModel):
    job_id: str
    status: Literal["queued"] = "queued"


def create_app(
    root: Path,
    *,
    targets: dict[str, Path] | None = None,
    cache: Path | None = None,
    settings: Settings | None = None,
) -> FastAPI:
    """Target/cache roots are server configuration, never supplied as HTTP paths."""
    root = root.resolve()
    root.mkdir(parents=True, exist_ok=True)
    effective = settings or load_settings()
    configured = {key: value.resolve() for key, value in (targets or {}).items()}
    busy = threading.Lock()
    jobs: dict[str, dict[str, Any]] = {}
    app = FastAPI(title="TestForge local evidence API", version="1.0.0")

    @app.exception_handler(StarletteHTTPException)
    async def http_error(request: Request, error: StarletteHTTPException) -> JSONResponse:
        envelope = ViewResponse(
            run_id=request.path_params.get("run_id"),
            available=False,
            error=ApiError(code=f"HTTP_{error.status_code}", message=str(error.detail)),
        )
        return JSONResponse(envelope.model_dump(), status_code=error.status_code)

    @app.exception_handler(RequestValidationError)
    async def validation_error(request: Request, error: RequestValidationError) -> JSONResponse:
        envelope = ViewResponse(
            run_id=request.path_params.get("run_id"),
            available=False,
            error=ApiError(
                code="REQUEST_INVALID",
                message="Request validation failed.",
                details=[
                    {"location": list(item["loc"]), "type": item["type"]} for item in error.errors()
                ],
            ),
        )
        return JSONResponse(envelope.model_dump(), status_code=422)

    @app.exception_handler(Exception)
    async def unexpected_error(request: Request, error: Exception) -> JSONResponse:
        return JSONResponse(
            ViewResponse(
                run_id=request.path_params.get("run_id"),
                available=False,
                error=ApiError(code="INTERNAL_ERROR", message="Unable to read local evidence."),
            ).model_dump(),
            status_code=500,
        )

    def query(run_id: str) -> RunQueries:
        path = catalog(root).get(run_id)
        if path is None:
            raise HTTPException(404, "Stored run not found")
        return RunQueries(path)

    @app.get("/runs", response_model=ViewResponse)
    def runs() -> ViewResponse:
        return ViewResponse(data=[RunQueries(path).report() for path in catalog(root).values()])

    @app.get("/targets", response_model=ViewResponse)
    def list_targets() -> ViewResponse:
        from importlib.resources import files

        import yaml

        from testforge.analysis.scanner import scan_repository

        patterns = yaml.safe_load(
            files("testforge.analysis").joinpath("testability_patterns.yaml").read_text()
        )

        options = replay_options(cache)
        return ViewResponse(
            data={
                key: [
                    {
                        "function_id": f.function_id,
                        "exclusion": f.exclusion,
                        "eligible": f.exclusion is None,
                        "default_mutation_backend": effective.mutation_backend,
                        "replay_backends": options,
                    }
                    for f in scan_repository(path, effective, patterns)
                ]
                for key, path in configured.items()
            }
        )

    @app.get("/jobs/{job_id}", response_model=ViewResponse)
    def job(job_id: str) -> ViewResponse:
        if job_id not in jobs:
            raise HTTPException(404, "Job not found")
        result = dict(jobs[job_id])
        directory = root / job_id
        if result["status"] == "running" and (directory / "run.sqlite").is_file():
            try:
                report = RunQueries(directory).report()
                result["run_id"] = report["run_id"]
                result["progress"] = {
                    key: report.get(key) for key in ("run_id", "status", "counters", "functions")
                }
            except (ValueError, sqlite3.Error):
                pass  # A just-created database may not yet have its first report.
        return ViewResponse(run_id=result.get("run_id"), data=result)

    @app.post("/runs", status_code=202, response_model=ViewResponse)
    def start(request: RunRequest, tasks: BackgroundTasks) -> ViewResponse:
        if request.target not in configured or cache is None:
            raise HTTPException(400, "Target and replay cache must be configured on the server")
        if len(request.function_ids) != len(set(request.function_ids)):
            raise HTTPException(422, "Function selection must be unique")
        from importlib.resources import files

        import yaml

        from testforge.analysis.scanner import scan_repository

        patterns = yaml.safe_load(
            files("testforge.analysis").joinpath("testability_patterns.yaml").read_text()
        )
        eligible = {
            function.function_id
            for function in scan_repository(configured[request.target], effective, patterns)
            if function.exclusion is None
        }
        if set(request.function_ids) - eligible:
            raise HTTPException(422, "Select eligible functions from the configured target")
        backend = request.mutation_backend or effective.mutation_backend
        selected_settings = effective.model_copy(update={"mutation_backend": backend})
        selected_cache = cache
        if request.mutation_backend is not None or backend != "cosmic-ray":
            option = next(row for row in replay_options(cache) if row["name"] == backend)
            if not option["available"]:
                raise HTTPException(409, option["reason"])
            directory = recording_directory(cache, backend)
            if directory is None:
                raise HTTPException(409, "Compatible replay recording changed before queuing")
            selected_cache = directory
        if not busy.acquire(blocking=False):
            raise HTTPException(409, "A run is already active")
        identity = uuid4().hex
        jobs[identity] = {"status": "queued", "mode": "replay", "mutation_backend": backend}

        def work() -> None:
            from testforge.gen.llm.replay import ReplayProvider
            from testforge.gen.tf_pipeline import generate_tf

            try:
                jobs[identity]["status"] = "running"
                result = generate_tf(
                    configured[request.target],
                    root / identity,
                    selected_settings,
                    provider=ReplayProvider(selected_cache),
                    model=request.model
                    or (
                        "openai/gpt-oss-120b"
                        if request.provider == "groq"
                        else "gemini-3.1-flash-lite"
                    ),
                    provider_name=request.provider,
                    function_ids=request.function_ids,
                    method=request.method,
                    sample_index=request.sample_index,
                    mode="replay",
                )
                jobs[identity].update(status=result["status"], run_id=result["run_id"])
            except Exception as error:
                jobs[identity].update(status="failed", error=str(error))
            finally:
                busy.release()

        tasks.add_task(work)
        return ViewResponse(data=StartResponse(job_id=identity).model_dump())

    @app.get("/runs/{run_id}/explain", response_model=ViewResponse)
    def explain(run_id: str, function_id: str) -> ViewResponse:
        try:
            return ViewResponse(
                run_id=run_id,
                run_directory=str(query(run_id).directory),
                available=True,
                data=query(run_id).explain(function_id),
            )
        except ValueError as error:
            raise HTTPException(404, str(error)) from error

    @app.get("/runs/{run_id}/functions", response_model=ViewResponse)
    def functions(run_id: str, function_id: str | None = None) -> ViewResponse:
        if function_id:
            return explain(run_id, function_id)
        return ViewResponse(
            run_id=run_id,
            run_directory=str(query(run_id).directory),
            available=True,
            data=query(run_id).report()["functions"],
        )

    @app.get("/runs/{run_id}/artifacts/{digest}", response_model=ViewResponse)
    def artifact(run_id: str, digest: str) -> ViewResponse:
        try:
            return ViewResponse(
                run_id=run_id,
                run_directory=str(query(run_id).directory),
                available=True,
                data=query(run_id).artifact(digest),
            )
        except ValueError as error:
            raise HTTPException(404, str(error)) from error

    @app.get("/runs/{run_id}/patch", response_model=ViewResponse)
    def patch(run_id: str) -> ViewResponse:
        path = query(run_id).directory / "generated.patch"
        if path.is_symlink():
            raise HTTPException(404, "Patch not found")
        return ViewResponse(
            run_id=run_id,
            run_directory=str(query(run_id).directory),
            available=path.is_file(),
            data=path.read_text() if path.is_file() else None,
        )

    @app.get("/runs/{run_id}/{view}", response_model=ViewResponse)
    def view(
        run_id: str,
        view: Literal["baseline", "risk", "progress", "quality", "evaluation", "metrics"],
    ) -> ViewResponse:
        data = query(run_id).view(view)
        return ViewResponse(
            run_id=run_id,
            run_directory=str(query(run_id).directory),
            available=data is not None,
            data=data,
        )

    return app
