"""Prepare offline pilot inputs; live provider execution is not implemented yet."""

from typing import Literal, TypedDict

from scripts.make_demo_repo import build_sources
from testforge.gen.contracts import CriticResponse, WriterResponse


class PilotPrompt(TypedDict):
    """Identify one offline pilot role and its constructed demo context."""

    role: Literal["writer", "critic"]
    prompt: str


def make_prompts() -> list[PilotPrompt]:
    """Prepare five Writer/Critic pairs from supplied synthetic demo modules."""
    sources = build_sources()
    modules = [
        (path, source)
        for path, source in sources.items()
        if path.startswith("demo/") and "def " in source
    ][:5]
    prompts: list[PilotPrompt] = []
    for path, source in modules:
        context = f"Constructed demo fixture, not evaluation evidence.\nModule: {path}\n{source}"
        prompts.append(
            {
                "role": "writer",
                "prompt": (
                    "Write pytest tests for a boundary condition in this module. "
                    "Return JSON with test_code and assertions (line, basis, note). "
                    "Use basis docstring, type_hint, call_site or none.\n" + context
                ),
            }
        )
        prompts.append(
            {
                "role": "critic",
                "prompt": (
                    "Review this constructed weak-assertion scenario: a test only checks "
                    "that a returned value is not None. No actual mutant has been run. "
                    "Suggest a stronger boundary assertion grounded in the docstring. "
                    "Return JSON with diagnosis (wrong_expected_value, missing_setup, "
                    "wrong_call, weak_assertion or other), evidence, fix_instruction and "
                    "suspects_source_bug. Do not claim observed execution evidence.\n" + context
                ),
            }
        )
    return prompts


def redact(text: str, credentials: list[str]) -> str:
    """Remove configured credentials, including overlapping values; ignore empty ones."""
    for credential in sorted(set(credentials) - {""}, key=lambda value: (-len(value), value)):
        text = text.replace(credential, "[REDACTED]")
    return text


def make_observed_prompts() -> list[PilotPrompt]:
    """Construct actual assertion failures on trusted fixture code, never model output."""
    import ast
    import subprocess
    import sys
    import tempfile

    examples = [
        ("pricing", "calculate_price", "10, 10"),
        ("shipping", "shipping_cost", "6, 100"),
        ("inventory", "reorder_quantity", "1, 5, 2"),
        ("text", "normalize_name", "'  Alice  '"),
        ("stats", "mean", "[1, 3]"),
    ]
    prompts: list[PilotPrompt] = []
    for module, function, arguments in examples:
        source = build_sources()[f"demo/{module}.py"]
        tree = ast.parse(source)
        node = next(n for n in tree.body if isinstance(n, ast.FunctionDef) and n.name == function)
        function_source = ast.get_source_segment(source, node)
        candidate = (
            f"def test_boundary():\n    assert {function}({arguments}) == 'deliberately wrong'\n"
        )
        with tempfile.TemporaryDirectory(prefix="testforge-pilot-") as directory:
            result = subprocess.run(
                [sys.executable, "-c", f"{function_source}\n{candidate}\ntest_boundary()"],
                cwd=directory,
                capture_output=True,
                text=True,
                timeout=10,
            )
        if result.returncode != 1 or "AssertionError" not in result.stderr:
            raise RuntimeError("Pilot fixture did not produce the expected assertion failure")
        context = (
            f"Constructed demo fixture; import path demo.{module}. "
            f"No research evidence.\n{function_source}\n"
        )
        prompts.append(
            {
                "role": "writer",
                "prompt": (
                    "Write pytest boundary tests for this function. Return JSON with test_code "
                    "(a single Python source string, never a list) and "
                    "assertions, each containing line, basis (docstring|type_hint|call_site|none), "
                    "and note.\n" + context
                ),
            }
        )
        prompts.append(
            {
                "role": "critic",
                "prompt": (
                    "Diagnose this observed logic failure in a deliberately incorrect hand-written "
                    "test. Category ASSERTION_MISMATCH. Executed only trusted fixture code in dev "
                    "mode, not safe for untrusted code. Return JSON with diagnosis "
                    "(wrong_expected_value|missing_setup|wrong_call|weak_assertion|other), "
                    "evidence "
                    "(list of strings), fix_instruction, suspects_source_bug (boolean).\n"
                    + context
                    + "Candidate:\n"
                    + candidate
                    + "Traceback:\n"
                    + "\n".join(result.stderr.splitlines()[-40:])
                ),
            }
        )
    return prompts


def main() -> None:
    """Run the authorized bounded pilot; save redacted evidence after every request."""
    import argparse
    import json
    import os
    import time
    import urllib.error
    from dataclasses import asdict
    from datetime import UTC, datetime
    from pathlib import Path

    from testforge.core.config import load_settings
    from testforge.gen.llm.pilot_provider import HTTPPilotProvider

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--provider", choices=["groq", "gemini"], required=True)
    parser.add_argument("--model", required=True)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    if args.output.exists():
        parser.error("Refusing to overwrite pilot evidence")
    keys = {}
    env_file = Path(".env")
    if env_file.exists():
        for line in env_file.read_text().splitlines():
            if "=" in line and not line.lstrip().startswith("#"):
                name, value = line.split("=", 1)
                keys[name.strip()] = value.strip().strip("\"'")
    credentials = [
        os.environ.get(name) or keys.get(name, "") for name in ("GROQ_API_KEY", "GEMINI_API_KEY")
    ]
    key = credentials[0 if args.provider == "groq" else 1]
    if not key:
        parser.error("Provider key is missing")
    settings = load_settings(Path("config/defaults.yaml"))
    provider = HTTPPilotProvider(args.provider, key, args.model, settings.llm_temperature)
    records: list[dict[str, object]] = []
    args.output.parent.mkdir(parents=True, exist_ok=True)
    for index, prompt in enumerate(make_observed_prompts()):
        for attempt in range(2):
            started = time.perf_counter()
            record: dict[str, object] = {
                "index": index,
                "attempt": attempt + 1,
                "role": prompt["role"],
                "prompt": prompt["prompt"],
                "provider": args.provider,
                "requested_model": args.model,
                "effective_config": settings.model_dump(),
                "config_hash": settings.config_hash,
                "mode": "live-pilot",
                "started_at": datetime.now(UTC).isoformat(),
                "request_options": {
                    "temperature": settings.llm_temperature,
                    "max_tokens": 2048,
                    "reasoning_effort": "low",
                },
            }
            retry = False
            try:
                completion = provider.complete(prompt["prompt"])
                record.update(asdict(completion))
                schema = WriterResponse if prompt["role"] == "writer" else CriticResponse
                try:
                    schema.model_validate_json(completion.content)
                    record["json_valid"] = True
                except ValueError:
                    record["json_valid"] = False
                    retry = attempt == 0
            except urllib.error.HTTPError as error:
                record["http_status"] = error.code
                record["error"] = redact(error.read().decode(errors="replace"), credentials)
                record["rate_headers"] = {
                    k: v
                    for k, v in error.headers.items()
                    if k.lower().startswith("x-ratelimit") or k.lower() == "retry-after"
                }
                retry = (
                    error.code in (429, 500, 502, 503, 504)
                    or (error.code == 400 and "json_validate_failed" in str(record["error"]))
                ) and attempt == 0
            except (OSError, ValueError, KeyError, IndexError) as error:
                record["error_type"] = type(error).__name__
            record["latency_seconds"] = time.perf_counter() - started
            records.append(record)
            args.output.write_text(redact(json.dumps(records, indent=2), credentials) + "\n")
            status = record.get(
                "http_status", "response" if "content" in record else "transport error"
            )
            print(
                f"{args.provider} prompt {index + 1}/10 attempt {attempt + 1}: "
                f"valid={record.get('json_valid', False)} status={status}",
                flush=True,
            )
            if record.get("http_status") in (401, 403, 404):
                return
            if not retry:
                break
            time.sleep(15)
        time.sleep(3)


if __name__ == "__main__":
    main()
