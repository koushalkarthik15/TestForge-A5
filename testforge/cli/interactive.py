"""Guided argument collection, sharing the ordinary run execution path."""

import argparse
import shlex
import sys
from datetime import UTC, datetime
from pathlib import Path
from typing import Any
from uuid import uuid4

import yaml

from testforge.api.replay_backends import recording_directory, replay_options
from testforge.core.config import Settings, load_settings

ROOT = Path(__file__).resolve().parents[2]


def load_profiles() -> list[dict[str, Any]]:
    """Read only checkout-owned run profiles, without target context or secrets."""
    path = ROOT / "config/run_profiles.yaml"
    try:
        data = yaml.safe_load(path.read_text()) if path.is_file() else []
    except yaml.YAMLError:
        raise ValueError("Invalid run profile YAML. Check config/run_profiles.yaml.") from None
    if not isinstance(data, list) or any(not isinstance(row, dict) for row in data):
        raise ValueError("Run profiles must contain a list of mappings")
    required = {"name", "target", "cache", "config", "output_root", "provider", "model"}
    for row in data:
        if not required.issubset(row) or any(
            not isinstance(row[key], str) or not row[key] for key in required
        ):
            raise ValueError("Each run profile requires nonempty name, path and provider fields")
        functions = row.get("function_ids")
        if (
            not isinstance(functions, list)
            or not functions
            or any(not isinstance(value, str) or not value for value in functions)
        ):
            raise ValueError("Saved profiles require explicit recorded function IDs")
    if len({row["name"] for row in data}) != len(data):
        raise ValueError("Run profile names must be unique")
    return data


def apply_preparation_selection(settings: Settings, args: argparse.Namespace) -> Settings:
    """Validate the same explicit choices before guided printing and execution."""
    selections = {
        name: getattr(args, name)
        for name in (
            "preparation_install_target",
            "preparation_extras",
            "preparation_requirement_files",
        )
        if getattr(args, name, None) is not None
    }
    try:
        return Settings.model_validate({**settings.model_dump(), **selections})
    except ValueError:
        raise ValueError(
            "Invalid preparation selection. "
            "Check --install-target, --test-extra and --requirements-file."
        ) from None


def choose(label: str, options: list[str], default: int = 1) -> str:
    if not options:
        raise ValueError(f"{label} has no available choices")
    print(f"\n{label}")
    for index, value in enumerate(options, 1):
        print(f"  {index}. {value}")
    while True:
        answer = input(f"Choice [{default}]: ").strip() or str(default)
        if answer.isdecimal() and 1 <= int(answer) <= len(options):
            return options[int(answer) - 1]
        print("Enter one of the listed numbers.")


def existing_path(value: str, *, directory: bool) -> Path:
    path = Path(value).expanduser().resolve()
    if not (path.is_dir() if directory else path.is_file()):
        raise ValueError(f"Expected an existing {'directory' if directory else 'file'}: {path}")
    return path


def complete_run_arguments(args: argparse.Namespace) -> None:
    """Prompt only for a bare command in a terminal. Complete commands stay unchanged."""
    if all(getattr(args, key, None) is not None for key in ("target", "output", "cache")):
        return
    if any(getattr(args, key, None) is not None for key in ("target", "output", "cache")):
        raise ValueError("Provide target, --output and --cache together, or use bare testforge run")
    if not sys.stdin.isatty():
        raise ValueError(
            "An interactive terminal is required for guided setup. "
            "Supply target, --output and --cache for automation."
        )
    try:
        _collect(args)
    except (EOFError, KeyboardInterrupt):
        raise ValueError("Run setup cancelled. No execution started.") from None


def _collect(args: argparse.Namespace) -> None:
    profiles = load_profiles()
    names = [str(profile["name"]) for profile in profiles]
    print("\nTESTFORGE\nGuided run setup")
    selection = choose("Run source", [*names, "Custom repository"])
    profile = next((row for row in profiles if row["name"] == selection), None)
    if profile is not None:
        values = dict(profile)
        # Profile paths are checkout-relative regardless of the caller's working directory.
        for key in ("target", "cache", "config", "output_root"):
            values[key] = str(ROOT / values[key])
        mode = "replay"
    else:
        mode = choose("Execution mode", ["replay", "live-record"])
        values = {
            "target": input("Repository directory: ").strip(),
            "cache": input("Recording cache directory: ").strip(),
            "config": input("Experiment YAML file (Enter for defaults): ").strip(),
            "output_root": input("Viewer results directory [artifacts/runs]: ").strip()
            or "artifacts/runs",
            "provider": choose("Provider", ["groq", "gemini"]),
            "as_of": input("Reproducible analysis date (Enter for current date): ").strip() or None,
        }
        default_model = (
            "openai/gpt-oss-120b" if values["provider"] == "groq" else "gemini-3.1-flash-lite"
        )
        values["model"] = input(f"Model [{default_model}]: ").strip() or default_model
        function = input("Function ID (Enter for highest-risk function): ").strip()
        values["function_ids"] = [function] if function else None
    if not values["cache"]:
        raise ValueError("An explicit recording cache directory is required")
    args.target = existing_path(values["target"], directory=True)
    args.cache = Path(values["cache"]).expanduser().resolve()
    if mode == "replay":
        existing_path(str(args.cache), directory=True)
    args.config = existing_path(values["config"], directory=False) if values.get("config") else None
    try:
        settings = apply_preparation_selection(load_settings(args.config), args)
    except yaml.YAMLError:
        raise ValueError(
            "Invalid experiment YAML. Check the selected configuration file."
        ) from None
    options = replay_options(args.cache)
    available = [
        str(row["name"]) for row in options if row["available" if mode == "replay" else "enabled"]
    ]
    for row in options:
        if row["name"] not in available:
            print(f"{row['name']} unavailable — {row['reason']}")
    default_backend = (
        available.index(settings.mutation_backend) + 1
        if settings.mutation_backend in available
        else 1
    )
    args.mutation_backend = choose("Mutation backend", available, default_backend)
    if mode == "replay":
        recording = recording_directory(args.cache, args.mutation_backend)
        if recording is None:
            raise ValueError("Compatible replay recordings changed before confirmation")
        args.cache = recording
    args.mode = mode
    args.provider = values["provider"]
    args.model = values["model"]
    args.function_ids = values.get("function_ids")
    args.top = None if args.function_ids else 1
    args.as_of = values.get("as_of")
    args.method = "TF"
    args.sample_index = 0
    parent = Path(values["output_root"]).expanduser().resolve()
    if parent.is_relative_to(args.target):
        raise ValueError("Viewer results must be outside the target repository")
    args.output = parent / f"run-{datetime.now(UTC):%Y%m%d-%H%M%S}-{uuid4().hex[:8]}"
    if mode == "live-record" and (
        settings.max_llm_calls is None or settings.max_total_tokens is None
    ):
        raise ValueError(
            "Live setup requires finite call and token limits in the experiment config"
        )
    print(f"\nMode {mode} | Backend {args.mutation_backend}")
    print(f"Target {args.target}\nResults {args.output}")
    print(f"Provider limits {settings.max_llm_calls} calls / {settings.max_total_tokens} tokens")
    print(
        "Functions "
        + (", ".join(args.function_ids) if args.function_ids else "highest-risk eligible function")
    )
    command = [
        "testforge",
        "run",
        str(args.target),
        "--output",
        str(args.output),
        "--cache",
        str(args.cache),
        "--mode",
        mode,
        "--method",
        args.method,
        "--provider",
        args.provider,
        "--model",
        args.model,
        "--mutation-backend",
        args.mutation_backend,
    ]
    for function in args.function_ids or []:
        command.extend(["--function-id", function])
    if args.top:
        command.extend(["--top", str(args.top)])
    if getattr(args, "preparation_install_target", None):
        command.append("--install-target")
    for value in getattr(args, "preparation_extras", None) or []:
        command.extend(["--test-extra", value])
    for value in getattr(args, "preparation_requirement_files", None) or []:
        command.extend(["--requirements-file", value])
    if args.config:
        command.extend(["--config", str(args.config)])
    if args.as_of:
        command.extend(["--as-of", args.as_of])
    print("\nReproducible command\n" + shlex.join(command))
    if mode == "live-record":
        print("Live mode sends code snippets to the selected model provider.")
    if input("\nStart this run? [y/N]: ").strip().lower() not in {"y", "yes"}:
        raise ValueError("Run setup cancelled. No execution started.")
