"""Small-fixture serial ablations; no backend ranking or production default changes."""

import hashlib
import json
import random
import subprocess
import time
from functools import partial
from pathlib import Path
from statistics import median
from typing import Any

from testforge.analysis.baseline import collect_baseline
from testforge.analysis.scanner import scan_repository
from testforge.core.config import Settings
from testforge.core.events import EventType
from testforge.core.reasons import ReasonCode
from testforge.core.resources import resource_path
from testforge.exec.isolated import IsolatedSession
from testforge.exec.sandbox import snapshot
from testforge.exec.validity import validate_candidate
from testforge.mutation.backends import backend_version
from testforge.mutation.container import WarmContainer, image_for_backend
from testforge.mutation.evidence import emit
from testforge.mutation.orchestrator import MutationOrchestrator
from testforge.mutation.registry import BackendRegistry
from testforge.mutation.selection import select_tests
from testforge.mutation.session import MutationSession


def conditions() -> dict[str, dict[str, bool]]:
    """Reuse one all-on control for the three independent off comparisons."""
    control = dict(test_selection=True, kill_matrix=True, early_stop=True)
    return {"all_on": control, **{key + "_off": {**control, key: False} for key in control}}


SOURCE = '''def boundary(x):
    """Return one for nonnegative x, otherwise zero."""
    result = 0
    if x >= 0:
        result = 1
    return result


def price(x):
    """Double x, subtracting one only when the doubled value exceeds ten."""
    value = x * 2
    if value > 10:
        value -= 1
    return value


def decision(x, flag):
    """Return one only for a true flag and positive x."""
    result = 0
    if flag and x > 0:
        result = 1
    return result
'''
STRONG = {
    "boundary": "assert [boundary(x) for x in (-2,-1,0,1,2)] == [0,0,1,1,1]",
    "price": "assert [price(x) for x in (-2,0,5,6)] == [-4,0,10,11]",
    "decision": (
        "assert [decision(x,f) for x,f in "
        "((0,False),(0,True),(1,True),(1,False),(-1,True))] == [0,0,1,0,0]"
    ),
}


def observe(
    folder: Path,
    settings: Settings,
    identity: str,
    kind: str,
    payload: dict[str, object],
    reason: ReasonCode | None,
) -> None:
    emit(folder, settings, identity, EventType(kind), payload, reason)


def disable_reuse(session: MutationSession) -> None:
    """Clear only the current measurement case's disposable kill evidence."""
    session.current = None
    with session.matrix.connection:
        session.matrix.connection.execute("DELETE FROM kills")


def validate_resume(report: dict[str, Any], identity: dict[str, Any]) -> set[tuple[str, int, str]]:
    """Reject mixed measurement identities and ambiguous completed cases."""
    for field, value in identity.items():
        if report.get(field) != value:
            raise ValueError(f"Resume mismatch: {field}")
    completed: set[tuple[str, int, str]] = set()
    mutants: dict[str, list[str]] = {}
    for row in report["rows"]:
        name = row["function_id"].removeprefix("sample.py::")
        key = (name, row["repeat_index"], row["condition"])
        if key in completed:
            raise ValueError("Duplicate completed measurement case")
        if name not in STRONG or row["features"] != conditions().get(row["condition"]):
            raise ValueError("Resume mismatch: case features")
        if name in mutants and mutants[name] != row["mutant_keys"]:
            raise ValueError("Resume mismatch: mutant identities")
        mutants[name] = row["mutant_keys"]
        completed.add(key)
    return completed


def measure_orchestration(
    output: Path, settings: Settings, *, repeats: int = 3, resume: bool = False
) -> dict[str, Any]:
    """Measure native work with validated fixed tests and an exact final pass.

    Kill-reuse off clears only this case's disposable matrix and prior kill
    snapshot before timed passes. Both disabled reuse layers are disclosed.
    Setup, iteration, final and total times are separate; all canaries remain on.
    """
    if repeats < 1:
        raise ValueError("Positive repeat count required")
    image = subprocess.check_output(
        [
            "docker",
            "image",
            "inspect",
            "--format",
            "{{.Id}}",
            image_for_backend(settings.mutation_backend),
        ],
        text=True,
        timeout=30,
    ).strip()
    BackendRegistry(
        resource_path(f"docs/verification/{settings.mutation_backend}-enablement.json")
    ).require(settings.mutation_backend, backend_version(settings.mutation_backend), image)
    output.mkdir(parents=True, exist_ok=resume)
    target = output / "fixture"
    target.mkdir(exist_ok=resume)
    existing_source = target / "sample.py"
    if resume and existing_source.read_text() != SOURCE:
        raise ValueError("Resume mismatch: fixture source")
    if not resume:
        existing_source.write_text(SOURCE)
    existing_tests = (
        "from sample import boundary,price,decision\n"
        "def test_boundary():\n    assert boundary(1)>=0\n"
        "def test_price():\n    assert price(1)>=0\n"
        "def test_decision():\n    assert decision(1,True)>=0\n"
        "def test_unrelated():\n    assert sum(range(5))==10\n"
    )
    if resume:
        if (target / "test_existing.py").read_text() != existing_tests:
            raise ValueError("Resume mismatch: fixture tests")
    else:
        (target / "test_existing.py").write_text(existing_tests)
    protected = snapshot(target)
    functions = {
        f.qualified_name: f for f in scan_repository(target, settings, {}) if f.exclusion is None
    }
    cases = [
        (name, repeat, label, flags)
        for name in STRONG
        for repeat in range(repeats)
        for label, flags in conditions().items()
    ]
    random.Random(settings.llm_seed).shuffle(cases)
    expected_keys: dict[str, set[str]] = {}
    rows: list[dict[str, Any]] = []
    result: dict[str, Any] = {
        "schema_v": 1,
        "label": "small-fixture measurement",
        "backend": settings.mutation_backend,
        "backend_version": backend_version(settings.mutation_backend),
        "image_id": image,
        "operator_policy_hash": hashlib.sha256(
            Path(__file__).parents[1].joinpath("mutation/operators.py").read_bytes()
        ).hexdigest(),
        "effective_config": settings.model_dump(mode="json"),
        "repeats": repeats,
        "kill_matrix_off_scope": "disable prior-snapshot and persistent accepted-kill reuse",
        "control_reuse": "one all_on control per function/repeat serves all three ablations",
        "rows": rows,
        "status": "running",
    }
    completed: set[tuple[str, int, str]] = set()
    if resume:
        prior = json.loads((output / "report.json").read_text())
        identity = {key: value for key, value in result.items() if key not in {"rows", "status"}}
        completed = validate_resume(prior, identity)
        if not completed <= {(n, r, c) for n, r, c, _ in cases}:
            raise ValueError("Resume mismatch: case outside planned repeats")
        rows.extend(prior["rows"])
        for row in rows:
            expected_keys[row["function_id"].split("::")[1]] = set(row["mutant_keys"])
        backup = output / "report-before-resume.json"
        if not backup.exists():
            backup.write_bytes((output / "report.json").read_bytes())
    for name, repeat, label, flags in cases:
        if (name, repeat, label) in completed:
            continue
        folder = output / f"{name}-{repeat}-{label}"
        attempt = 0
        while folder.exists():
            attempt += 1
            folder = output / f"{name}-{repeat}-{label}-continuation-{attempt}"
        started = time.perf_counter()
        with WarmContainer(target, settings, folder) as sandbox:
            execution = IsolatedSession(sandbox)
            baseline = collect_baseline(
                target, list(functions.values()), settings, executor=execution
            )
            if baseline.environment_failed or baseline.failing_tests:
                raise RuntimeError("Measurement baseline failed")
            function = functions[name]
            measurement = baseline.functions[function.function_id]
            full = list(baseline.execution.tests)
            selected = select_tests(
                full,
                measurement.tests,
                [],
                sorted({node.split("::")[0] for node in measurement.tests}),
            )
            tests = tuple(selected if flags["test_selection"] else full)
            session = MutationOrchestrator(settings).start_session(
                execution, function, folder / "cache"
            )
            session.observe = partial(observe, folder, settings, function.function_id)
            try:
                keys = {m.mutant_key for m in session.mutants}
                if name in expected_keys and keys != expected_keys[name]:
                    raise RuntimeError("Measurement mutants changed between conditions")
                expected_keys[name] = keys
                initial = session.evaluate(tests, final=True, early=False)
                session.commit(initial)
                code = f"from sample import {name}\ndef test_strong():\n    {STRONG[name]}\n"
                filename = f"test_{name}.py"
                validity = validate_candidate(target, code, filename, settings, executor=execution)
                if not validity.valid:
                    raise RuntimeError("Constructed measurement candidate is invalid")
                relative = "generated/" + filename
                execution.add_test(relative, code)
                suite = tuple(dict.fromkeys([*tests, relative]))
                setup_seconds = time.perf_counter() - started

                if not flags["kill_matrix"]:
                    disable_reuse(session)
                before_seconds = session.seconds
                iteration_started = time.perf_counter()
                proposal = session.evaluate(
                    suite,
                    new_tests=(relative,) if flags["kill_matrix"] else None,
                    final=False,
                    early=flags["early_stop"],
                )
                iteration_wall = time.perf_counter() - iteration_started
                iteration_native = session.seconds - before_seconds
                session.commit(proposal)
                iteration_skips = proposal.scores().counts.get("UNRUN", 0)
                if not flags["kill_matrix"]:
                    disable_reuse(session)
                final_started = time.perf_counter()
                final = session.evaluate(suite, final=True, early=False)
                final_wall = time.perf_counter() - final_started
                session.commit(final)
                if final.scores().raw is None or final.scores().errors:
                    raise RuntimeError("Measurement final score is not exact/error-free")
                rows.append(
                    {
                        "function_id": function.function_id,
                        "repeat_index": repeat,
                        "condition": label,
                        "features": flags,
                        "mutant_keys": sorted(keys),
                        "setup_seconds": setup_seconds,
                        "iteration_wall_seconds": iteration_wall,
                        "iteration_native_seconds": iteration_native,
                        "final_wall_seconds": final_wall,
                        "total_wall_seconds": time.perf_counter() - started,
                        "mutation_seconds": session.seconds,
                        "selected_test_count": len(tests),
                        "full_test_count": len(full),
                        "early_stop_skips": iteration_skips,
                        "matrix_hits": session.cache_hits,
                        "final_raw_score": final.scores().raw,
                        "final_counts": final.scores().counts,
                        "validity_3_of_3": validity.valid,
                        "canaries": "mandatory on every evaluation pass",
                    }
                )
                (folder / "final-snapshot.json").write_text(final.model_dump_json(indent=2))
            finally:
                session.close()
        rows[-1]["total_wall_seconds"] = time.perf_counter() - started
        emit(
            folder,
            settings,
            function.function_id,
            EventType.MUTATION_COMPLETED,
            {"measurement": rows[-1], "snapshot": final.model_dump(mode="json")},
        )
        if snapshot(target) != protected:
            raise RuntimeError("INVALID: measurement fixture changed")
        (output / "report.json").write_text(json.dumps(result, indent=2) + "\n")
    result["status"] = "completed"
    result["original_unchanged"] = snapshot(target) == protected
    (output / "report.json").write_text(json.dumps(result, indent=2) + "\n")
    return result


def summarize_measurement(report: dict[str, Any]) -> dict[str, Any]:
    """Descriptive paired ratios; never a broad performance or backend conclusion."""
    if report["status"] != "completed":
        raise ValueError("Incomplete measurement cannot be summarized as completed")
    pairs: dict[tuple[str, int], dict[str, Any]] = {}
    for row in report["rows"]:
        pair = pairs.setdefault((row["function_id"], row["repeat_index"]), {})
        if row["condition"] in pair:
            raise ValueError("Duplicate measurement condition")
        pair[row["condition"]] = row
    if not pairs or any(set(pair) != set(conditions()) for pair in pairs.values()):
        raise ValueError("Incomplete measurement pairs")
    result: dict[str, Any] = {
        "label": "small-fixture descriptive paired measurement",
        "scope": "three independent ablations share each all-on control; serial laptop execution",
        "ablations": {},
    }
    for feature in ("test_selection", "kill_matrix", "early_stop"):
        ratios: dict[str, list[float]] = {"wall": [], "native": [], "iteration": []}
        for pair in pairs.values():
            on, off = pair["all_on"], pair[feature + "_off"]
            if on["mutant_keys"] != off["mutant_keys"]:
                raise ValueError("Paired mutant identities differ")
            if on["final_raw_score"] != off["final_raw_score"]:
                raise ValueError("Paired final score differs")
            for label, field in (
                ("wall", "total_wall_seconds"),
                ("native", "mutation_seconds"),
                ("iteration", "iteration_wall_seconds"),
            ):
                if on[field] <= 0:
                    raise ValueError("Measured timing denominator must be positive")
                ratios[label].append(off[field] / on[field])
        result["ablations"][feature] = {
            "paired_cases": len(pairs),
            **{f"median_off_on_{label}_ratio": median(values) for label, values in ratios.items()},
        }
    return result
