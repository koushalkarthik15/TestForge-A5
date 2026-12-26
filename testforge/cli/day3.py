"""Full TF, stored explanations and loopback API commands."""

import argparse
import json
import subprocess
import time
from pathlib import Path

from testforge.core.config import load_settings


def add_commands(commands: argparse._SubParsersAction) -> None:  # type: ignore[type-arg]
    run = commands.add_parser("run", help="Run full TF in Docker; replay by default")
    run.add_argument("target", type=Path, nargs="?")
    run.add_argument("--output", type=Path)
    run.add_argument("--cache", type=Path)
    run.add_argument("--method", choices=["TF", "TF-R"], default="TF")
    run.add_argument("--mode", choices=["replay", "live-record"], default="replay")
    run.add_argument("--provider", choices=["groq", "gemini"], default="groq")
    run.add_argument("--model")
    run.add_argument("--function-id", action="append", dest="function_ids")
    run.add_argument("--top", type=int)
    run.add_argument("--sample-index", type=int, default=0)
    run.add_argument("--config", type=Path)
    run.add_argument(
        "--install-target",
        action="store_true",
        default=None,
        dest="preparation_install_target",
        help="Prepare a certified editable target installation",
    )
    run.add_argument(
        "--test-extra",
        action="append",
        dest="preparation_extras",
        help="Select a declared project test extra; repeat for multiple extras",
    )
    run.add_argument(
        "--requirements-file",
        action="append",
        dest="preparation_requirement_files",
        help="Select a repository-relative requirements file; repeat as needed",
    )
    run.add_argument("--mutation-backend", choices=["cosmic-ray", "mutmut", "inhouse"])
    run.add_argument("--as-of")
    explanation = commands.add_parser("explain", help="Print stored decision trail")
    explanation.add_argument("function_id")
    explanation.add_argument("--run", required=True, type=Path)
    evaluation = commands.add_parser("evaluate", help="Run isolated, recorded method comparisons")
    evaluation.add_argument("target", type=Path)
    evaluation.add_argument("--output", required=True, type=Path)
    evaluation.add_argument("--cache", required=True, type=Path)
    evaluation.add_argument("--config", required=True, type=Path)
    evaluation.add_argument("--function-id", action="append", required=True, dest="function_ids")
    evaluation.add_argument("--method", action="append", choices=["A", "B", "C", "TF", "TF-R"])
    evaluation.add_argument("--repeats", type=int, default=3)
    evaluation.add_argument("--resume", action="store_true")
    evaluation.add_argument("--provider", choices=["groq", "gemini"], default="groq")
    evaluation.add_argument("--model")
    evaluation.add_argument("--mode", choices=["replay", "live-record"], default="replay")
    evaluation.add_argument("--constructed", action="store_true")
    compare = commands.add_parser(
        "mutation-compare", help="Measure enabled mutation backends without ranking"
    )
    compare.add_argument("function_id")
    compare.add_argument("--target", type=Path, required=True)
    compare.add_argument("--output", type=Path, required=True)
    compare.add_argument("--config", type=Path)
    compare.add_argument("--test-id", action="append", default=[])
    measurement = commands.add_parser(
        "orchestration-measure", help="Run small-fixture feature ablations"
    )
    measurement.add_argument("--output", type=Path, required=True)
    measurement.add_argument("--config", type=Path)
    measurement.add_argument("--repeats", type=int, default=3)
    measurement.add_argument("--resume", action="store_true")
    derived = commands.add_parser("derive", help="Rebuild stored metric/dashboard views")
    derived.add_argument("--run", required=True, type=Path)
    derived.add_argument("--import-analysis", action="store_true")
    server = commands.add_parser("serve", help="Serve local stored-run API on loopback")
    server.add_argument("--runs", required=True, type=Path)
    server.add_argument("--config", type=Path, help="Experiment settings for browser replays")
    server.add_argument("--target", type=Path)
    server.add_argument("--cache", type=Path)
    server.add_argument("--port", type=int, default=8000)


def handle(args: argparse.Namespace, parser: argparse.ArgumentParser) -> bool:
    if args.command == "orchestration-measure":
        from testforge.eval.measurement import measure_orchestration

        result = measure_orchestration(
            args.output, load_settings(args.config), repeats=args.repeats, resume=args.resume
        )
        print(f"Small-fixture measurement: {result['status']}; {len(result['rows'])} rows")
        return True
    if args.command == "mutation-compare":
        from importlib.resources import files

        import yaml

        from testforge.analysis.scanner import scan_repository
        from testforge.eval.backend_compare import compare_checkpoint

        settings = load_settings(args.config)
        patterns = yaml.safe_load(
            files("testforge.analysis").joinpath("testability_patterns.yaml").read_text()
        )
        function = next(
            (
                f
                for f in scan_repository(args.target, settings, patterns)
                if f.function_id == args.function_id and f.exclusion is None
            ),
            None,
        )
        if function is None:
            parser.error("Select an eligible function from the target")
        print(
            json.dumps(
                compare_checkpoint(args.target, args.output, function, settings, args.test_id),
                indent=2,
            )
        )
        return True
    if args.command == "evaluate":
        from testforge.eval.protocol import EvaluationProtocol
        from testforge.eval.runner import run_evaluation
        from testforge.gen.llm.provider import HTTPProvider, load_credentials
        from testforge.gen.llm.replay import PairedRecordingProvider, ReplayProvider

        settings = load_settings(args.config)
        if settings.max_total_tokens is None:
            parser.error("Evaluation config must declare a positive max_total_tokens budget")
        protocol = EvaluationProtocol(
            function_ids=args.function_ids,
            methods=args.method or ["A", "B", "C", "TF", "TF-R"],
            repeats=args.repeats,
            provider=args.provider,
            model=args.model
            or ("openai/gpt-oss-120b" if args.provider == "groq" else "gemini-3.1-flash-lite"),
            max_total_tokens=settings.max_total_tokens,
            mode=args.mode,
            constructed=args.constructed,
        )
        eval_credentials = (
            load_credentials()
            if args.mode == "live-record" and any(method != "A" for method in protocol.methods)
            else {}
        )
        evaluation_provider = (
            PairedRecordingProvider(
                HTTPProvider(settings, eval_credentials), args.cache, provenance="real-provider"
            )
            if eval_credentials
            else ReplayProvider(args.cache)
        )
        print(f"Evaluation mode: {args.mode}; Docker isolated; selected-test mutation proxy.")
        print("Tests run locally; live mode sends snippets to the configured provider.")
        report = run_evaluation(
            args.target,
            args.output,
            settings,
            protocol,
            evaluation_provider,
            credentials=tuple(eval_credentials.values()),
            resume=args.resume,
        )
        print(
            f"Status: {report['status']}; retained measurement rows: {len(report['measurements'])}"
        )
        return True
    if args.command == "derive":
        from testforge.store.derived import rebuild_views

        print(json.dumps(rebuild_views(args.run, import_analysis=args.import_analysis), indent=2))
        return True
    if args.command == "explain":
        from testforge.store.queries import RunQueries

        print(json.dumps(RunQueries(args.run).explain(args.function_id), indent=2))
        return True
    if args.command == "serve":
        import uvicorn

        from testforge.api.app import create_app

        app = create_app(
            args.runs,
            targets={"demo": args.target} if args.target else {},
            cache=args.cache,
            settings=load_settings(args.config),
        )
        uvicorn.run(app, host="127.0.0.1", port=args.port)
        return True
    if args.command != "run":
        return False
    from testforge.cli.interactive import apply_preparation_selection, complete_run_arguments
    from testforge.cli.progress import ProgressDisplay, result_lines

    try:
        complete_run_arguments(args)
    except (ValueError, OSError) as error:
        parser.error(str(error))
    from testforge.gen.llm.provider import HTTPProvider, LLMProvider, load_credentials
    from testforge.gen.llm.replay import RecordingProvider, ReplayProvider
    from testforge.gen.tf_pipeline import generate_tf

    settings = load_settings(args.config)
    if args.mutation_backend:
        settings = settings.model_copy(update={"mutation_backend": args.mutation_backend})
    try:
        settings = apply_preparation_selection(settings, args)
    except ValueError as error:
        parser.error(str(error))
    if args.sample_index < 0 or (args.top is not None and args.top < 1):
        parser.error("Sample index must be nonnegative and top must be positive")
    from testforge.cli.handoff import Viewer, completion_lines

    try:
        viewer = Viewer.from_environment()
    except ValueError as error:
        parser.error(str(error))
    model = args.model or (
        "openai/gpt-oss-120b" if args.provider == "groq" else "gemini-3.1-flash-lite"
    )
    provider: LLMProvider = ReplayProvider(args.cache)
    credentials: dict[str, str] = {}
    if args.mode == "live-record":
        credentials = load_credentials()
        provider = RecordingProvider(
            HTTPProvider(settings, credentials), args.cache, provenance="real-provider"
        )
    print(f"Mode: {args.mode}; Docker isolated. Mutation score is a selected-test proxy.")
    print("Tests run locally; live mode sends code snippets to the configured provider.")
    docker_help = (
        "Docker could not inspect the required mutation image. "
        "Wake Docker Desktop and enable Ubuntu under Settings > Resources > WSL Integration. "
        "Run 'docker info' in Ubuntu, then confirm the configured mutation image is installed. "
        "Retry the command after Docker is ready.\n"
    )
    output_preexisting = args.output.exists()
    started = time.monotonic()
    try:
        with ProgressDisplay(args.output, len(args.function_ids) if args.function_ids else None):
            report = generate_tf(
                args.target,
                args.output,
                settings,
                provider=provider,
                model=model,
                method=args.method,
                provider_name=args.provider,
                function_ids=args.function_ids,
                top_n=args.top,
                mode=args.mode,
                sample_index=args.sample_index,
                credentials=tuple(credentials.values()),
                as_of=args.as_of,
            )
    except KeyboardInterrupt:
        parser.exit(130, "Run interrupted. Existing evidence is retained.\n")
    except FileNotFoundError as error:
        parser.exit(2, docker_help if error.filename == "docker" else f"{error}\n")
    except subprocess.SubprocessError as error:
        command = getattr(error, "cmd", ())
        if isinstance(command, (list, tuple)) and list(command[:3]) == [
            "docker",
            "image",
            "inspect",
        ]:
            parser.exit(2, docker_help)
        raise
    except (ValueError, OSError, RuntimeError) as error:
        from testforge.cli.failed_run import publish_readiness_failure

        failed = (
            None
            if output_preexisting
            else publish_readiness_failure(
                args.output,
                settings,
                args.mode,
                time.monotonic() - started,
                tuple(credentials.values()),
            )
        )
        if failed is not None:
            for line in result_lines(
                failed, time.monotonic() - started, output=args.output, config=args.config
            ):
                print(line)
            print(f"Evidence: {args.output.resolve()}")
            for line in completion_lines(failed, args.output, viewer):
                print(line)
        parser.exit(2, f"{error}\n")
    for line in result_lines(
        report, time.monotonic() - started, output=args.output, config=args.config
    ):
        print(line)
    print(f"Evidence: {args.output.resolve()}")
    from testforge.store.queries import RunQueries

    if (args.output / "run.sqlite").is_file():
        persisted = RunQueries(args.output).report()
        if persisted.get("run_id") == report.get("run_id"):
            for line in completion_lines(persisted, args.output, viewer):
                print(line)
    if report["status"] != "completed":
        parser.exit(2, f"{report.get('error', report['status'])}\n")
    return True
