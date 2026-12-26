"""Prepare isolated backend metadata and reuse source/image/recipe-bound evidence."""

import copy
import hashlib
import json
from pathlib import Path
from typing import Any
from uuid import uuid4

from testforge.core.config import Settings
from testforge.exec.guard import execution_guard
from testforge.exec.metadata import (
    dependency_rows,
    discover_metadata,
    merge_metadata,
    parse_metadata,
)
from testforge.exec.preparation import preparation_plan
from testforge.exec.prepared import CORE_PACKAGES, build_prepared_image, preparation_recipe_hash
from testforge.exec.project import assess_environment
from testforge.exec.sandbox import snapshot
from testforge.exec.wheels import acquire_wheels


def _hash(value: Any) -> str:
    return hashlib.sha256(
        json.dumps(value, sort_keys=True, separators=(",", ":")).encode()
    ).hexdigest()


def metadata_recipe_hash() -> str:
    from testforge.mutation import container

    return _hash(
        [
            preparation_recipe_hash(),
            Path(__file__).read_text(),
            Path(__file__).with_name("metadata.py").read_text(),
            Path(container.__file__).read_text(),
        ]
    )


def _build_project(project: dict[str, Any], rows: list[dict[str, Any]]) -> dict[str, Any]:
    value = copy.deepcopy(project)
    value.update(
        runtime_dependencies=rows,
        optional_dependencies={},
        pytest_dependencies=[],
        unresolved=[],
        metadata_required=False,
    )
    value["package"]["enabled"] = False
    return value


def prepare_metadata(
    target: Path,
    project: dict[str, Any],
    image: str,
    runtime: dict[str, Any],
    output: Path,
    settings: Settings,
    *,
    mode: str,
) -> dict[str, Any]:
    """Resolve dynamic/legacy metadata before any provider or target-test execution."""
    if not project.get("metadata_required", False):
        return project
    if output.resolve().is_relative_to(target.resolve()):
        raise ValueError("Metadata preparation output must be outside the target")
    output.mkdir(parents=True, exist_ok=True)
    source = snapshot(target)
    identity = _hash(
        {
            "source": source,
            "image": image,
            "runtime": runtime,
            "recipe": metadata_recipe_hash(),
            "config": settings.config_hash,
            "project": project,
        }
    )
    cache = output.parent / ".testforge-metadata"
    if cache.is_symlink():
        raise ValueError("Metadata cache directory must not be a symlink")
    cache.mkdir(parents=True, exist_ok=True)
    path = cache / (identity + ".json")
    evidence: dict[str, Any] = {
        "schema_v": 1,
        "identity": identity,
        "status": "checking",
        "source_hashes": source,
        "base_image_id": image,
        "recipe_hash": metadata_recipe_hash(),
    }
    proof = output / "metadata-preparation.json"

    def save() -> None:
        pending = proof.with_suffix(".pending")
        pending.write_text(json.dumps(evidence, indent=2, sort_keys=True) + "\n")
        pending.replace(proof)

    def unchanged() -> None:
        if snapshot(target) != source:
            raise ValueError("Target source changed during metadata preparation")

    save()
    try:
        with execution_guard(path.with_suffix(".lock"), wait_s=settings.preparation_timeout_s):
            unchanged()
            cached = None
            try:
                if path.is_symlink():
                    raise ValueError("Symlinked metadata cache")
                data = json.loads(path.read_text())
                payload = data["payload"]
                if data["identity"] == identity and data["sha256"] == _hash(payload):
                    cached = payload
            except (OSError, ValueError, KeyError, TypeError):
                pass
            if cached is not None:
                result = merge_metadata(project, cached["metadata"], _hash([identity, cached]))
                result["build_dependencies"] = cached["build_dependencies"]
                evidence.update(
                    status="resolved",
                    cache="hit",
                    project=result,
                    metadata_image_id=cached["metadata_image_id"],
                )
                save()
                return result
            if mode != "live-record":
                raise ValueError(
                    "Replay requires intact cached metadata for the matching "
                    "source, image and recipe hashes. "
                    "Prepare in live mode first"
                )
            current_image, current_runtime = image, runtime
            build_rows = list(project["build_dependencies"])
            toolchain = {
                name: version
                for name, version in runtime["packages"].items()
                if name.lower().replace("_", "-") in CORE_PACKAGES
            }

            def build_if_needed(rows: list[dict[str, Any]], phase: str) -> None:
                nonlocal current_image, current_runtime
                build_project = _build_project(project, rows)
                plan = preparation_plan(
                    target, build_project, requirement_files=[], toolchain=toolchain
                )
                if plan["blockers"]:
                    raise ValueError(
                        "Build dependencies have unresolved direct references or version conflicts"
                    )
                if not assess_environment(build_project, current_runtime, plan=plan):
                    return
                acquisition = output / (phase + "-acquisition")
                acquire_wheels(plan, current_image, acquisition, settings)
                prepared = build_prepared_image(
                    acquisition,
                    output / (phase + "-image"),
                    settings,
                    expected_plan=plan["identity"],
                    base_runtime=current_runtime,
                )
                current_image, current_runtime = prepared["image_id"], prepared["runtime"]
                if assess_environment(build_project, current_runtime, plan=plan):
                    raise ValueError(
                        "Prepared metadata environment does not satisfy build dependencies"
                    )

            build_if_needed(build_rows, "metadata-declared-build")
            unchanged()
            requirements = discover_metadata(
                target,
                current_image,
                output / "metadata-build-requirements",
                settings,
                project,
                operation="requirements",
            )
            build_rows.extend(dependency_rows(requirements["requirements"], runtime))
            build_if_needed(build_rows, "metadata-hook-build")
            unchanged()
            raw = discover_metadata(
                target, current_image, output / "metadata-discovery", settings, project
            )
            metadata = parse_metadata(raw["metadata"], runtime)
            unchanged()
            payload = {
                "metadata": metadata,
                "build_dependencies": build_rows,
                "metadata_image_id": current_image,
            }
            result = merge_metadata(project, metadata, _hash([identity, payload]))
            result["build_dependencies"] = build_rows
            binding = {"identity": identity, "payload": payload, "sha256": _hash(payload)}
            pending = path.with_suffix("." + uuid4().hex + ".pending")
            pending.write_text(json.dumps(binding, sort_keys=True) + "\n")
            pending.replace(path)
            evidence.update(
                status="resolved", cache="built", project=result, metadata_image_id=current_image
            )
            save()
            return result
    except BaseException as error:
        evidence.update(
            status="failed",
            failure_type=type(error).__name__,
            action="Check offline backend support, declared build requirements and cached metadata",
        )
        save()
        raise
