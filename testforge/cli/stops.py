"""Actionable terminal explanations derived from persisted stop evidence."""

import shlex
from pathlib import Path
from typing import Any

from testforge.store.queries import RunQueries

STOP_MESSAGES = {
    "SKIP_BUDGET": "Stopped because the configured budget could not support further work.",
    "ESCALATE_RETRY_CAP": "Stopped at the candidate retry limit.",
    "STOP_REPETITION": "Stopped because repeated candidates added no new evidence.",
    "STOP_PLATEAU": "Stopped because recent attempts made no measured progress.",
    "ESCALATE_ENVIRONMENT": (
        "Stopped because execution or provider setup failed. Inspect the stored error."
    ),
    "ESCALATE_POSSIBLE_SOURCE_BUG": "Stopped with a source-bug hypothesis requiring review.",
}


def count(value: Any) -> str:
    return f"{value:,}" if type(value) is int and value >= 0 else "unavailable"


def limit_count(settings: dict[str, Any], key: str) -> str:
    if key in settings and settings[key] is None:
        return "unlimited"
    return count(settings.get(key))


def stop_lines(
    report: dict[str, Any], output: Path | None = None, config: Path | None = None
) -> list[str]:
    states = report.get("functions", [])
    lines = []
    for state in states:
        reason = state.get("reason_code")
        if reason in STOP_MESSAGES:
            lines.append(
                f"  Why {state.get('function_id', 'function')} stopped — {STOP_MESSAGES[reason]}"
            )
            attempts = state.get("attempts") or []
            failure = attempts[-1].get("failure") if attempts else None
            if isinstance(failure, dict) and failure.get("message"):
                lines.append(
                    "  Last candidate failure — " + str(failure["message"]).splitlines()[0]
                )
    if not any(state.get("reason_code") == "SKIP_BUDGET" for state in states):
        return lines
    settings = report.get("effective_config") or {}
    usage = report.get("counters") or {}
    input_tokens, output_tokens = usage.get("input_tokens"), usage.get("output_tokens")
    total = (
        input_tokens + output_tokens
        if type(input_tokens) is int and type(output_tokens) is int
        else None
    )
    limit = settings.get("max_total_tokens")
    lines.extend(
        [
            "\nBUDGET DETAILS",
            f"  Model attempts recorded {count(usage.get('llm_calls'))} / "
            f"{limit_count(settings, 'max_llm_calls')}",
            f"  Input tokens {count(input_tokens)} | Output tokens {count(output_tokens)}",
            f"  Total recorded tokens {count(total)} / {limit_count(settings, 'max_total_tokens')}",
        ]
    )
    if any(state.get("sampled_attempt_tokens_estimated") for state in states):
        lines.append("  Some recorded token usage is estimated.")
    if type(total) is int and type(limit) is int and total >= limit:
        lines.append("  Limiting setting max_total_tokens was reached.")
    calls, call_limit = usage.get("llm_calls"), settings.get("max_llm_calls")
    if type(calls) is int and type(call_limit) is int and calls >= call_limit:
        lines.append("  Limiting setting max_llm_calls was reached.")
    if type(total) is int and type(limit) is int and total > limit:
        lines.append(f"  Recorded usage exceeded the configured token limit by {total - limit:,}.")
    if settings.get("max_mutation_seconds") is not None:
        lines.append(
            f"  Mutation seconds {usage.get('mutation_seconds', 'unavailable')} / "
            f"{settings['max_mutation_seconds']}"
        )
    if output is not None:
        try:
            for call in RunQueries(output).rows("llm_calls"):
                message = call.get("error")
                if isinstance(message, str) and message.startswith("Budget stop"):
                    lines.append("  " + message)
        except (ValueError, OSError):
            lines.append("  Next-request reservation details unavailable from this stored run.")
    lines.append(
        "  Change max_total_tokens, max_llm_calls or max_mutation_seconds in "
        f"{config or 'your experiment YAML'} to adjust the corresponding limit."
    )
    if config is not None:
        next_config = config.with_name(config.stem + "-next" + config.suffix)
        lines.append(
            "  Copy settings for the next run: cp -n -- "
            f"{shlex.quote(str(config))} {shlex.quote(str(next_config))}"
        )
        lines.append(f"  Edit {next_config}, then select that YAML file in testforge run.")
    lines.append(
        "  Start a fresh run after reviewing the new limit. "
        "Use fresh live output and recording directories."
    )
    lines.append(
        "  A larger budget allows further attempts. "
        "Candidate validity and acceptance checks still apply."
    )
    return lines
