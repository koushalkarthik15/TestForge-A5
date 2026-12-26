"""Stored error explanations must preserve status and avoid guessing provenance."""

import json

from testforge.mutation.runner import Execution, execution_reason, normalize


def output(message, filters=None):
    value = {
        "warning_policy": {
            "schema_v": 1,
            "config_file": "pyproject.toml",
            "repository_filters": filters if filters is not None else ["error"],
            "command_line_filters": [],
            "interpreter_filters": [],
        },
        "collection_errors": [{"nodeid": "generated/test_case.py", "message": message}],
    }
    return "TESTFORGE_REPORT=" + json.dumps(value) + "\nTESTFORGE_PYTEST_EXIT=3\n"


def test_warning_promotion_names_repository_rule_and_keeps_error():
    text = output('SyntaxError: "is" with \'str\' literal. Did you mean "=="?')
    raw = Execution(output=text, timed_out=False, duration_s=1)
    assert normalize(text, False, "killed")[0] == "ERROR"
    reason = execution_reason(raw, "ERROR", 3)
    assert "Repository warning policy" in reason
    assert "pyproject.toml" in reason and "SyntaxWarning" in reason


def test_genuine_syntax_error_is_not_labelled_as_a_warning():
    raw = Execution(output=output("SyntaxError: invalid syntax"), timed_out=False, duration_s=1)
    assert "Repository warning policy promoted" not in execution_reason(raw, "ERROR", 3)
    assert "invalid syntax" in execution_reason(raw, "ERROR", 3)


def test_uncertain_origin_remains_unavailable():
    raw = Execution(
        output=output("SyntaxError: \"is\" with 'str' literal", filters=[]),
        timed_out=False,
        duration_s=1,
    )
    reason = execution_reason(raw, "ERROR", 3)
    assert "Repository warning policy promoted" not in reason
    assert "unavailable" in reason


def test_legacy_wrapper_output_remains_supported():
    raw = Execution(output="TESTFORGE_PYTEST_EXIT=3\n", timed_out=False, duration_s=1)
    assert "wrapper_exit=3" in execution_reason(raw, "ERROR", 3)


def test_cli_groups_repository_error_reasons_without_dropping_other_cases():
    from testforge.cli.progress import mutation_error_lines

    reason = (
        "Repository warning policy promoted SyntaxWarning during collection. "
        "Rule source pyproject.toml.\nDiagnostic SyntaxError"
    )
    rows = [
        {"status": "ERROR", "status_reason": reason},
        {"status": "ERROR", "status_reason": reason},
        {"status": "KILLED"},
        {"status": "SURVIVED"},
        {"status": "NOT_COVERED"},
    ]
    text = "\n".join(mutation_error_lines(rows))
    assert "Mutation errors 2" in text
    assert "Sampled outcomes 5, unrun 0" in text
    assert text.count("Rule source pyproject.toml") == 1
    assert rows[0]["status"] == "ERROR"
