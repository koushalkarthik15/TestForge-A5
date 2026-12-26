"""Persist pre-generation readiness without changing target rules or run verdicts."""

import copy
import hashlib
import json
import re
from pathlib import Path
from typing import Any

from testforge.core.config import Settings
from testforge.exec.preparation import preparation_plan
from testforge.exec.project import assess_environment, inspect_project


class Readiness:
    """One fresh output directory owns its preparation evidence, including failures."""

    def __init__(self, target: Path, output: Path, settings: Settings) -> None:
        if not target.is_dir():
            raise ValueError("Target repository must exist")
        if output.resolve().is_relative_to(target.resolve()):
            raise ValueError("Output must be outside the target repository")
        output.mkdir(parents=True, exist_ok=False)
        self.path = output / "readiness.json"
        self.data: dict[str, Any] = {
            "schema_v": 1,
            "status": "checking",
            "scope": "Certified execution image and existing isolated analysis/preflight",
            "target": str(target.resolve()),
            "backend": settings.mutation_backend,
            "config_hash": settings.config_hash,
            "layout": "src" if (target / "src").is_dir() else "flat",
            "preparation_inputs": {},
            "provider_requests_during_readiness": 0,
            "checks": [],
            "not_assessed": [
                "Declared dependency resolution and installation",
                "Project Python version constraints",
                "Pre-generation mutation health",
            ],
        }
        self.save()
        try:
            self.data["preparation_inputs"] = {
                name: hashlib.sha256((target / name).read_bytes()).hexdigest()
                for name in (
                    "pyproject.toml",
                    "setup.py",
                    "setup.cfg",
                    "requirements.txt",
                    "requirements-dev.txt",
                    "dev.requirements.txt",
                    "tox.ini",
                    "pytest.ini",
                    "pytest.toml",
                )
                if (target / name).is_file() and not (target / name).is_symlink()
            }
        except OSError as error:
            raise self.block(
                "repository_inputs",
                "Could not read declared preparation inputs.",
                "Check file permissions and retry with a fresh output directory.",
            ) from error
        try:
            self.data["project"] = inspect_project(target)
            self.data["preparation"] = preparation_plan(
                target,
                self.data["project"],
                extras=settings.preparation_extras,
                install_target=settings.preparation_install_target,
                requirement_files=settings.preparation_requirement_files,
            )
        except ValueError as error:
            raise self.block(
                "project_metadata",
                str(error),
                "Check static project declarations and supported configuration formats. "
                "Retry with a fresh output directory.",
            ) from error
        except OSError as error:
            raise self.block(
                "project_metadata",
                "Project or pytest metadata could not be read.",
                "Check file permissions and retry with a fresh output directory.",
            ) from error
        self.save()

    def save(self) -> None:
        pending = self.path.with_suffix(".pending")
        pending.write_text(json.dumps(self.data, indent=2, sort_keys=True) + "\n")
        pending.replace(self.path)

    def passed(self, stage: str, evidence: dict[str, Any]) -> None:
        self.data["checks"].append({"stage": stage, "status": "passed", **evidence})
        self.save()

    def block(self, stage: str, message: str, action: str) -> RuntimeError:
        self.data["status"] = "blocked"
        self.data["checks"].append(
            {"stage": stage, "status": "blocked", "message": message, "action": action}
        )
        self.save()
        return RuntimeError(f"{message} {action}\nReadiness evidence {self.path}")

    def ready(self) -> None:
        self.data["status"] = "ready_for_generation"
        self.save()

    def record_analysis(
        self, analysis: dict[str, Any], runtime: dict[str, Any], plan: dict[str, Any]
    ) -> None:
        """Persist supplied evidence only; callers retain control of readiness verdicts.

        Historical reports need not contain an execution or command. In particular,
        the worker command is preserved as stored, never reconstructed as pytest argv.
        This adds artifact evidence, not event, state or API contract fields.
        """
        baseline = analysis.get("baseline") or {}
        execution = baseline.get("execution") or {}
        reasons = []
        if not execution:
            reasons.append("Baseline execution evidence is unavailable")
        else:
            if execution.get("returncode") not in (0, 1):
                reasons.append("Baseline did not complete a normal pytest run")
            if execution.get("timed_out"):
                reasons.append("Baseline exceeded the configured timeout")
            if execution.get("collection_errors"):
                reasons.append("Baseline collection failed")
            if execution.get("protected_unchanged") is not True:
                reasons.append("Unchanged target files were not established")
            if execution.get("writes_blocked"):
                reasons.append("Baseline attempted blocked writes")
            if not execution.get("tests"):
                reasons.append("Executed test outcomes are unavailable")
            if not execution.get("coverage") or execution.get("coverage_error"):
                reasons.append("Baseline coverage measurement is unavailable")
            if baseline.get("environment_failed"):
                reasons.append("Analysis reported a baseline environment failure")
        status = (
            "unavailable"
            if reasons
            else (
                "failed"
                if execution.get("returncode") == 1
                or baseline.get("failing_tests")
                or "failed" in (execution.get("tests") or {}).values()
                else "passed"
            )
        )
        self.data["baseline"] = {
            "status": status,
            "reason": "; ".join(reasons) if reasons else "Measured existing-test outcomes",
            "environment_failed": baseline.get("environment_failed"),
            "returncode": execution.get("returncode"),
            "tests": copy.deepcopy(execution.get("tests") or {}),
            "failing_tests": copy.deepcopy(baseline.get("failing_tests") or []),
            "report": "analysis/report.json",
        }
        command = execution.get("command")
        available = (
            isinstance(command, list)
            and bool(command)
            and all(isinstance(part, str) for part in command)
        )
        self.data["pytest_invocation"] = {
            "command": copy.deepcopy(command) if available else None,
            "source": "baseline.execution.command" if available else None,
            "reason": "Exact stored execution command; may invoke the pytest worker"
            if available
            else "Historical analysis has no stored baseline command",
        }
        self.data["environment"] = copy.deepcopy(runtime)
        self.data["preparation"] = copy.deepcopy(plan)
        assessments: dict[str, Any] = {
            "python": {"status": "unavailable", "reason": "Measured Python is unavailable"},
            "dependencies": {
                "status": "unavailable",
                "reason": "; ".join(plan.get("blockers") or [])
                or "Resolved preparation inputs and measured installed versions are required",
            },
            "mutation": {
                "status": "unavailable",
                "reason": baseline.get("mutation_status")
                or analysis.get("mutation_status")
                or "Analysis does not measure pre-generation mutation health",
            },
        }
        project = self.data.get("project") or {}
        measured_runtime = isinstance(runtime.get("python"), str) and bool(runtime["python"])
        if measured_runtime and isinstance(runtime.get("packages"), dict):
            try:
                problems = assess_environment(project, runtime, plan=plan)
            except (KeyError, TypeError, ValueError):
                pass  # Older/incomplete evidence must not become a successful assessment.
            else:
                self.data["environment_problems"] = problems
                assessments["python"] = {
                    "status": "assessed",
                    "reason": "Project Python constraint compared with measured image interpreter"
                    if project.get("requires_python")
                    else "No project Python constraint declared; image interpreter measured",
                    "problems": [p for p in problems if p["kind"] == "python_constraint"],
                }
                if plan.get("status") == "inputs_resolved" and not plan.get("blockers"):
                    assessments["dependencies"] = {
                        "status": "assessed",
                        "reason": "Selected declarations compared with installed versions; "
                        "does not establish undeclared dependencies or plugin activation",
                        "problems": [p for p in problems if p["kind"] != "python_constraint"],
                    }
        self.data["assessments"] = assessments
        cleared = {
            label
            for key, label in (
                ("python", "Project Python version constraints"),
                ("dependencies", "Declared dependency resolution and installation"),
            )
            if assessments[key]["status"] == "assessed"
        }
        self.data["not_assessed"] = [
            item for item in self.data.get("not_assessed", []) if item not in cleared
        ]
        self.save()

    def analysis_failure(self, analysis: dict[str, Any]) -> str:
        baseline = (analysis.get("baseline") or {}).get("execution") or {}
        preflight = analysis.get("preflight") or {}
        executions = [
            baseline,
            preflight.get("collection") or {},
            *(preflight.get("executions") or []),
        ]
        for execution in executions:
            if execution.get("timed_out"):
                return "Isolated baseline/preflight tests exceeded the configured timeout."
            failures = execution.get("failures") or []
            for failure in failures:
                module = failure.get("missing_module")
                if isinstance(module, str) and all(
                    part.isidentifier() for part in module.split(".")
                ):
                    return (
                        f"Isolated analysis could not import module {module}. "
                        "Check target installation and declared test dependencies in the "
                        "certified image; import names do not identify installable packages."
                    )
            text = "\n".join(
                str(value)
                for value in (
                    execution.get("stderr", ""),
                    execution.get("stdout", ""),
                    *(execution.get("collection_errors") or []),
                    *(failure.get("traceback", "") for failure in failures),
                )
            )
            plugins = re.search(r"Missing required plugins:\s*([^\r\n]+)", text)
            if plugins:
                # Echo only requirement-like tokens, never arbitrary diagnostic lines.
                names = re.findall(r"[A-Za-z0-9_.-]+(?:[<>=!~]+[A-Za-z0-9.*]+)?", plugins.group(1))[
                    :12
                ]
                return (
                    "Pytest reported missing required plugins: " + ", ".join(names) + ". "
                    "Prepare the declared plugin requirements in the certified image."
                )
            plugin = re.search(r"Error importing plugin [\"']?([A-Za-z_][\w.]*)", text)
            if plugin:
                return (
                    f"Pytest could not import plugin {plugin.group(1)}. "
                    "Check pytest configuration and declared plugin dependencies."
                )
            module_match = re.search(
                r"ModuleNotFoundError: No module named ['\"]([A-Za-z_][\w.]*)['\"]", text
            )
            if module_match:
                return (
                    f"Isolated analysis could not import module {module_match.group(1)}. "
                    "Check target installation and declared test dependencies; "
                    "do not infer a package name from the import."
                )
            if "unrecognized arguments:" in text:
                return (
                    "Pytest rejected configured arguments. Check pytest configuration and "
                    "declared plugin availability; the diagnostic alone does not identify "
                    "a missing package."
                )
            if "ConnectionRefusedError" in text or "[Errno 111] Connection refused" in text:
                return (
                    "Baseline/preflight observed a refused connection. Tests requiring "
                    "external services are unsupported in the network-isolated runner. "
                    "Review the failing test and repository service requirements; "
                    "a refused connection alone does not identify the service."
                )
        return "Isolated analysis/preflight failed. The cause requires analysis evidence review."
