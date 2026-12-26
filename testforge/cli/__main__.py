"""Trusted local analysis and Day 2 generation; replay is the generation default."""

import argparse
from pathlib import Path

from testforge.analysis.pipeline import analyze
from testforge.core.config import load_settings


def main() -> None:
    """Print ranked factors and persist evidence; never silently execute target tests."""
    parser = argparse.ArgumentParser(prog="testforge")
    commands = parser.add_subparsers(dest="command", required=True)
    command = commands.add_parser("analyze", help="Analyze a trusted local pytest repository")
    command.add_argument("target", type=Path)
    command.add_argument("--output", type=Path, required=True)
    command.add_argument(
        "--trusted-dev",
        action="store_true",
        required=True,
        help="Acknowledge dev mode, not safe for untrusted code",
    )
    command.add_argument("--as-of", help="Timezone-aware ISO timestamp for reproducible churn")
    command.add_argument("--top", type=int)
    command.add_argument("--candidate", type=Path, help="Validate a hand-written test_*.py file")
    command.add_argument("--config", type=Path)
    generation = commands.add_parser(
        "generate", help="Run method B/C on a trusted demo; replay by default"
    )
    generation.add_argument("target", type=Path)
    generation.add_argument("--output", type=Path, required=True)
    generation.add_argument("--cache", type=Path, required=True)
    generation.add_argument("--method", choices=["B", "C"], required=True)
    generation.add_argument("--mode", choices=["replay", "live-record"], default="replay")
    generation.add_argument("--trusted-dev", action="store_true", required=True)
    generation.add_argument("--provider", choices=["groq", "gemini"], default="groq")
    generation.add_argument("--model")
    generation.add_argument("--function-id", action="append", dest="function_ids")
    generation.add_argument("--sample-index", type=int, default=0)
    generation.add_argument("--top", type=int)
    generation.add_argument("--as-of")
    generation.add_argument("--config", type=Path)
    mutation = commands.add_parser("mutation-check", help="Run an isolated mutation checkpoint")
    mutation.add_argument("target", type=Path)
    mutation.add_argument("--file", required=True)
    mutation.add_argument("--start", type=int, required=True)
    mutation.add_argument("--end", type=int, required=True)
    mutation.add_argument("--output", type=Path, required=True)
    mutation.add_argument("--config", type=Path)
    mutation.add_argument("--mutation-backend", choices=["cosmic-ray", "mutmut", "inhouse"])
    mutation.add_argument("--test-id", action="append", default=[])
    from testforge.cli.day3 import add_commands, handle

    add_commands(commands)
    args = parser.parse_args()
    if handle(args, parser):
        return
    if args.command == "mutation-check":
        from testforge.mutation.orchestrator import MutationOrchestrator

        settings = load_settings(args.config)
        if args.mutation_backend:
            settings = settings.model_copy(update={"mutation_backend": args.mutation_backend})
        print("Isolated mutation checkpoint; no LLM calls. Scores apply to selected tests.")
        try:
            result = MutationOrchestrator(settings).run(
                args.target, args.file, args.start, args.end, args.output, covering=args.test_id
            )
        except (ValueError, OSError, RuntimeError) as error:
            parser.exit(2, f"{error}\n")
        print(f"Backend: {result['backend']} {result['backend_version']}")
        print(f"Demo/evaluation enabled: {bool(result['backend_enabled'])}")
        print(f"Status: {result['status']}; evidence: {args.output.resolve()}")
        from typing import Any, cast

        from testforge.cli.progress import mutation_error_lines

        records = cast(list[dict[str, Any]], result.get("results", []))
        for line in mutation_error_lines(records):
            print(line)
        return
    if args.command == "generate":
        from testforge.gen.llm.provider import HTTPProvider, load_credentials
        from testforge.gen.llm.replay import RecordingProvider, ReplayProvider
        from testforge.gen.pipeline import generate

        if args.sample_index < 0:
            parser.error("sample-index must be nonnegative")
        settings = load_settings(args.config)
        model = args.model or (
            "openai/gpt-oss-120b" if args.provider == "groq" else "gemini-3.1-flash-lite"
        )
        print(f"Generation mode: {args.mode}. dev mode, not safe for untrusted code.")
        print("Mutation unavailable. Tests run locally; live mode sends snippets to the provider.")
        credentials: dict[str, str] = {}
        from testforge.gen.llm.provider import LLMProvider

        provider: LLMProvider = ReplayProvider(args.cache)
        if args.mode == "live-record":
            credentials = load_credentials()
            provider = RecordingProvider(
                HTTPProvider(settings, credentials), args.cache, provenance="real-provider"
            )
        try:
            report = generate(
                args.target,
                args.output,
                settings,
                provider=provider,
                method=args.method,
                model=model,
                trusted_dev=args.trusted_dev,
                provider_name=args.provider,
                top_n=args.top,
                function_ids=args.function_ids,
                mode=args.mode,
                sample_index=args.sample_index,
                credentials=tuple(credentials.values()),
                as_of=args.as_of,
            )
        except (ValueError, OSError) as error:
            parser.exit(2, f"{error}\n")
        print(f"Status: {report['status']}; actual provider requests: {report['network_calls']}")
        for function in report["functions"]:
            print(
                f"{function['function_id']}: {function['status']}; "
                f"attempts={len(function['attempts'])}; kept={len(function['accepted_tests'])}"
            )
        print(f"Patch and evidence: {args.output.resolve()}")
        return
    print("dev mode, not safe for untrusted code; local execution, not replay.")
    print("This analysis workflow does not measure mutation or make LLM calls.")
    print("Tests run locally. Live generation sends snippets to the configured provider.")
    try:
        report = analyze(
            args.target,
            args.output,
            load_settings(args.config),
            trusted_dev=args.trusted_dev,
            as_of=args.as_of,
            top_n=args.top,
            candidate=args.candidate,
        )
    except (ValueError, OSError) as error:
        parser.exit(2, f"{error}\n")
    print("Risk     Gap     Complexity  Churn  Scope      Function")
    for row in report.get("ranked", []):
        print(
            f"{row['risk']:.3f}    {row['coverage_gap']:.3f}   {row['complexity']:>4}        "
            f"{row['churn_count']:>3}   {row['churn_scope']:<9}  {row['function_id']}"
        )
    print(f"Status: {report['status']}. Evidence: {args.output.resolve()}")
    if report["status"] != "analysis_complete":
        parser.exit(2)


if __name__ == "__main__":
    main()
