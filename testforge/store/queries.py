"""Read-only shared evidence queries for CLI explanations and API views."""

import hashlib
import json
import re
import sqlite3
from dataclasses import asdict
from difflib import unified_diff
from pathlib import Path
from typing import Any

from testforge.core.migrations import read_event
from testforge.core.state_migrations import read_function_state
from testforge.store.story import project_story


class RunQueries:
    """Only a selected run's stored data is readable; arbitrary paths are not artifacts."""

    def __init__(self, directory: Path) -> None:
        self.directory = directory.resolve()
        database = self.directory / "run.sqlite"
        if not database.is_file() or database.is_symlink():
            raise ValueError("Stored run database not found")

    def rows(self, table: str, function_id: str | None = None) -> list[dict[str, Any]]:
        if table not in {
            "runs",
            "functions",
            "attempts",
            "events",
            "mutants",
            "tests",
            "failures",
            "llm_calls",
            "metrics_function",
            "metrics_run",
            "risk_factors",
        }:
            raise ValueError("Unsupported query table")
        with sqlite3.connect(
            (self.directory / "run.sqlite").as_uri() + "?mode=ro", uri=True
        ) as connection:
            exists = connection.execute(
                "SELECT 1 FROM sqlite_master WHERE type='table' AND name=?", (table,)
            ).fetchone()
            if not exists:
                return []
            if function_id is not None:
                if table not in {
                    "functions",
                    "attempts",
                    "mutants",
                    "tests",
                    "failures",
                    "llm_calls",
                }:
                    raise ValueError("This table has no function-key query")
                cursor = connection.execute(
                    f"SELECT payload FROM {table} WHERE function_id=? ORDER BY rowid",
                    (function_id,),
                )
            else:
                cursor = connection.execute(f"SELECT payload FROM {table} ORDER BY rowid")
            return [json.loads(row[0]) for row in cursor]

    def report(self) -> dict[str, Any]:
        rows = self.rows("runs")
        if not rows:
            raise ValueError("Run metadata unavailable")
        report = rows[-1]
        report["functions"] = [
            read_function_state(row).model_dump(mode="json") for row in self.rows("functions")
        ]
        if "counters" not in report:
            names = (
                "llm_calls",
                "input_tokens",
                "output_tokens",
                "mutation_seconds",
                "wall_seconds",
            )
            report["counters"] = {
                name: sum(state["counters"][name] for state in report["functions"])
                for name in names
            }

        return report

    def analysis(self) -> dict[str, Any]:
        """Dashboard views use explicitly persisted analysis, never target files."""
        rows = self.rows("risk_factors")
        return next(
            (row for row in reversed(rows) if row.get("schema_v") == 1 and "source_sha256" in row),
            {},
        )

    def artifact(self, reference: str) -> Any:
        digest = reference.removeprefix("artifact:")
        if not re.fullmatch("[a-f0-9]{64}", digest):
            raise ValueError("Invalid artifact digest")
        for folder in ("artifacts", "objects", "analysis/artifacts"):
            path = self.directory / folder / (digest + ".json")
            if (
                path.is_file()
                and not path.is_symlink()
                and path.resolve().is_relative_to(self.directory)
            ):
                content = path.read_bytes()
                if hashlib.sha256(content).hexdigest() != digest:
                    raise ValueError("Artifact integrity failure")
                return json.loads(content)
        raise ValueError("Artifact not found")

    def explain(self, function_id: str) -> dict[str, Any]:
        state = next(
            (s for s in self.report()["functions"] if s["function_id"] == function_id), None
        )
        if state is None:
            analysis = self.analysis()
            risk = next(
                (
                    row
                    for row in analysis.get("ranked", []) or []
                    if row.get("function_id") == function_id
                ),
                None,
            )
            indexed = next(
                (
                    row
                    for row in analysis.get("functions", [])
                    if row.get("function_id") == function_id
                ),
                None,
            )
            if risk is None and indexed is None:
                raise ValueError("Function is not part of this stored run")
            return {
                "selected": False,
                "story": project_story(
                    {"function_id": function_id}, analysis, [], selected=False, repair=None
                ),
                "state": None,
                "risk": risk,
                "indexed_function": indexed,
                "timeline": [],
                "attempts": [],
                "mutants": [],
                "test_diffs": [],
            }
        timeline = []
        for row in self.rows("events"):
            event = read_event(row)
            if event.function_id in (None, function_id):
                item = event.model_dump(mode="json")
                item["details"] = [self.artifact(ref) for ref in event.evidence]
                timeline.append(item)
        previous = ""
        test_diffs = []
        for attempt in state["attempts"]:
            if not attempt.get("writer"):
                continue
            current = attempt["writer"]["test_code"]
            test_diffs.append(
                {
                    "attempt_id": attempt["attempt_id"],
                    "diff": "".join(
                        unified_diff(
                            previous.splitlines(keepends=True),
                            current.splitlines(keepends=True),
                            fromfile="previous candidate",
                            tofile=attempt.get("generated_path") or attempt["attempt_id"],
                        )
                    ),
                }
            )
            previous = current
        from testforge.store.derived import repair_evidence

        story = project_story(
            state,
            self.analysis(),
            timeline,
            selected=True,
            repair=repair_evidence(self, [read_function_state(state)]),
        )
        return {
            "story": story,
            "test_diffs": test_diffs,
            "selected": True,
            "state": state,
            "risk": state.get("risk"),
            "timeline": timeline,
            "attempts": [
                a for a in self.rows("attempts") if a["attempt_id"].startswith(function_id + ":")
            ],
            "mutants": self.rows("mutants", function_id),
        }

    @staticmethod
    def coverage_values(state: Any, after: bool) -> dict[str, object] | None:
        baseline = state.baseline
        if baseline is None or not baseline.available:
            return None
        lines = set(baseline.covered_lines)
        branches = set(baseline.covered_branches)
        if after:
            lines.update(line for a in state.attempts if a.kept for line in a.new_lines)
            branches.update(branch for a in state.attempts if a.kept for branch in a.new_branches)
        line_total = len(set(baseline.covered_lines) | set(baseline.missing_lines))
        branch_total = len(set(baseline.covered_branches) | set(baseline.missing_branches))
        return dict(
            covered_lines=sorted(lines),
            covered_branches=sorted(branches),
            line_fraction=len(lines) / line_total if line_total else None,
            branch_fraction=len(branches) / branch_total if branch_total else None,
        )

    def view(self, name: str) -> Any:
        report = self.report()
        if name == "metrics":
            rows = self.rows("metrics_run")
            if not rows:
                return None
            from testforge.presentation.summary import read_summary

            return {**rows[-1], "presentation_summary": read_summary(self)}
        if name == "progress":
            return report
        if name == "baseline":
            analysis = self.analysis()
            if not analysis:
                return None
            baseline = analysis.get("baseline") or {}
            execution = baseline.get("execution") or {}
            statuses = execution.get("tests")
            return {
                "baseline": {key: value for key, value in baseline.items() if key != "execution"},
                "baseline_summary": {
                    "passed": sum(status == "passed" for status in statuses.values())
                    if statuses is not None
                    else None,
                    "failed": sum(status == "failed" for status in statuses.values())
                    if statuses is not None
                    else None,
                    "skipped": sum(status == "skipped" for status in statuses.values())
                    if statuses is not None
                    else None,
                    "environment_failed": baseline.get("environment_failed"),
                    "wall_seconds": execution.get("wall_seconds"),
                    "coverage_summary": execution.get("coverage", {}).get("totals"),
                    "scope": execution.get("coverage", {}).get(
                        "testforge_coverage_format", "historical recorded scope"
                    ),
                },
                "projection_schema_v": 1,
                "functions": [
                    {
                        **row,
                        "eligible": row["exclusion"] is None if "exclusion" in row else None,
                        "exclusion_note": (row["exclusion"] or "Not applicable")
                        if "exclusion" in row
                        else None,
                    }
                    for row in analysis.get("functions", [])
                ],
                "low_history": any(
                    row.get("low_history") for row in analysis.get("ranked", []) or []
                ),
            }
        if name == "risk":
            return self.analysis().get("ranked")
        if name == "evaluation":
            return report.get("evaluation")
        if name == "quality":
            from testforge.core.models import FunctionState

            metric_rows = self.rows("metrics_run")
            canonical = metric_rows[-1].get("canonical_coverage", {}) if metric_rows else {}
            return [
                {
                    "function_id": s.function_id,
                    "health": (
                        metric_rows[-1].get("mutation_health", {}).get(s.function_id)
                        if metric_rows and "mutation_health" in metric_rows[-1]
                        else report.get("mutation_health", {}).get(s.function_id)
                    ),
                    "mutation_baseline_note": (
                        "Unavailable: no measured pre-bootstrap mutation baseline"
                        if s.mutation_baseline is None
                        else None
                    ),
                    "baseline": asdict(s.mutation_baseline.scores())
                    if s.mutation_baseline
                    else None,
                    "current": asdict(s.mutation_current.scores()) if s.mutation_current else None,
                    "scope": "selected-tests-only",
                    "operator_policy_hash": s.mutation_current.operator_policy_hash
                    if s.mutation_current
                    else None,
                    "coverage_before": canonical.get(s.function_id, {}).get(
                        "before", self.coverage_values(s, False)
                    ),
                    "coverage_after": canonical.get(s.function_id, {}).get(
                        "after", self.coverage_values(s, True)
                    ),
                    "coverage_scope": canonical.get(s.function_id, {}).get(
                        "scope", "function-local observations; cumulative evidence unavailable"
                    ),
                    "mutation_backend": s.mutation_current.backend if s.mutation_current else None,
                    "mutation_backend_version": s.mutation_current.backend_version
                    if s.mutation_current
                    else None,
                }
                for raw in report["functions"]
                for s in [FunctionState.model_validate(raw)]
            ]
        raise ValueError("Unsupported view")


def catalog(root: Path) -> dict[str, Path]:
    """Expose only real run databases under the configured root."""
    root = root.resolve()
    paths = (
        [root] if (root / "run.sqlite").is_file() else [p.parent for p in root.glob("*/run.sqlite")]
    )
    result = {}
    for directory in paths:
        if directory.is_symlink() or not directory.resolve().is_relative_to(root):
            continue
        try:
            report = RunQueries(directory).report()
        except (ValueError, sqlite3.Error):
            continue
        result[str(report["run_id"])] = directory
    return result
