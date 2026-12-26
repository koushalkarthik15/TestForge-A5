"""Static project resolution must preserve repository rules and uncertainty."""

import json

import pytest

from testforge.exec.project import assess_environment, inspect_project


def test_pep621_metadata_and_test_extra_are_explicit(tmp_path):
    (tmp_path / "pyproject.toml").write_text("""
[project]
requires-python = ">=3.12,<3.14"
dependencies = ["example-lib>=2"]
[project.optional-dependencies]
test = ["pytest>=8", "pytest-cov==6"]
[tool.pytest.ini_options]
filterwarnings = ["error"]
testpaths = ["checks"]
addopts = "--strict-markers"
""")
    value = inspect_project(tmp_path)
    assert value["requires_python"] == ">=3.12,<3.14"
    assert value["runtime_dependencies"][0]["name"] == "example-lib"
    assert value["test_extras"] == ["test"]
    assert value["pytest_config"] == "pyproject.toml"
    assert value["pytest_testpaths"] == ["checks"]
    assert value["warning_policy_present"] is True
    assert "pytest-cov" in [row["name"] for row in value["optional_dependencies"]["test"]]


def test_runtime_python_constraint_uses_image_version(tmp_path):
    (tmp_path / "pyproject.toml").write_text('[project]\nrequires-python = ">=3.13"\n')
    value = inspect_project(tmp_path)
    problems = assess_environment(value, {"python": "3.12.10", "packages": {}})
    assert any(problem["kind"] == "python_constraint" for problem in problems)
    assert not assess_environment(value, {"python": "3.13.2", "packages": {}})


def test_missing_and_incompatible_dependency_are_distinct(tmp_path):
    (tmp_path / "pyproject.toml").write_text('[project]\ndependencies = ["alpha>=2", "beta==1"]\n')
    problems = assess_environment(
        inspect_project(tmp_path), {"python": "3.12.10", "packages": {"alpha": "1"}}
    )
    assert {p["kind"] for p in problems} == {"missing_dependency", "dependency_version"}


def test_optional_extras_are_not_automatically_required(tmp_path):
    (tmp_path / "pyproject.toml").write_text("""
[project.optional-dependencies]
test = ["pytest-fake-plugin"]
other = ["other-library"]
""")
    value = inspect_project(tmp_path)
    assert not assess_environment(value, {"python": "3.12", "packages": {}})
    assert value["test_extras"] == ["test"]
    assert value["unresolved"]


def test_direct_url_credentials_do_not_enter_report(tmp_path):
    (tmp_path / "pyproject.toml").write_text(
        '[project]\ndependencies = ["example @ https://user:private-token@example.com/pkg.whl"]\n'
    )
    value = inspect_project(tmp_path)
    assert "private-token" not in json.dumps(value)
    assert value["runtime_dependencies"][0]["direct_reference"] is True
    assert value["unresolved"]


def test_symlink_metadata_is_blocked(tmp_path):
    (tmp_path / ".env").write_text("PRIVATE=secret")
    (tmp_path / "pyproject.toml").symlink_to(tmp_path / ".env")
    with pytest.raises(ValueError, match="symlink"):
        inspect_project(tmp_path)


def test_malformed_metadata_diagnostic_does_not_echo_content(tmp_path):
    (tmp_path / "pyproject.toml").write_text("PRIVATE-secret this is not TOML")
    with pytest.raises(ValueError) as error:
        inspect_project(tmp_path)
    assert "PRIVATE-secret" not in str(error.value)


def test_setup_cfg_static_dependencies_and_pytest_precedence(tmp_path):
    (tmp_path / "setup.cfg").write_text("""
[options]
python_requires = >=3.11
install_requires =
    demo-lib==1
[tool:pytest]
testpaths = oldtests
""")
    (tmp_path / "pytest.ini").write_text("[pytest]\ntestpaths = checks\nfilterwarnings = error\n")
    value = inspect_project(tmp_path)
    assert value["requires_python"] == ">=3.11"
    assert value["runtime_dependencies"][0]["name"] == "demo-lib"
    assert value["pytest_config"] == "pytest.ini"
    assert value["pytest_testpaths"] == ["checks"]


def test_dynamic_metadata_stays_unresolved_without_executing_setup(tmp_path):
    (tmp_path / "pyproject.toml").write_text('[project]\ndynamic = ["dependencies"]\n')
    (tmp_path / "setup.py").write_text('raise RuntimeError("MUST NOT EXECUTE")')
    value = inspect_project(tmp_path)
    assert any("dynamic" in reason.lower() for reason in value["unresolved"])


def test_requirement_markers_use_target_environment(tmp_path):
    (tmp_path / "pyproject.toml").write_text(
        "[project]\ndependencies = ['only-new; python_version >= \"3.13\"']\n"
    )
    value = inspect_project(tmp_path)
    assert not assess_environment(value, {"python": "3.12.10", "packages": {}})
    assert assess_environment(value, {"python": "3.13.2", "packages": {}})


def test_declared_dependency_version_exclusion_is_respected(tmp_path):
    (tmp_path / "pyproject.toml").write_text('[project]\ndependencies = ["example>=2,!=3.0rc1"]\n')
    problems = assess_environment(
        inspect_project(tmp_path), {"python": "3.12.10", "packages": {"example": "3.0rc1"}}
    )
    assert problems[0]["kind"] == "dependency_version"


def test_custom_testpaths_reach_baseline_executor(tmp_path):
    from testforge.analysis.baseline import collect_baseline
    from testforge.core.config import load_settings
    from testforge.exec.sandbox import ExecutionResult

    (tmp_path / "checks").mkdir()
    (tmp_path / "pytest.ini").write_text("[pytest]\ntestpaths = checks\n")
    paths_seen = []

    def execute(target, paths, timeout_s, **kwargs):
        paths_seen.extend(paths)
        return ExecutionResult(
            command=["pytest", *paths],
            returncode=0,
            timed_out=False,
            wall_seconds=0,
            stdout="",
            stderr="",
            protected_unchanged=True,
        )

    collect_baseline(tmp_path, [], load_settings(), executor=execute)
    assert paths_seen == ["checks"]


def test_testpaths_cannot_escape_repository(tmp_path):
    (tmp_path / "pytest.ini").write_text("[pytest]\ntestpaths = ../outside\n")
    with pytest.raises(ValueError, match="inside"):
        inspect_project(tmp_path)


def test_runtime_probe_has_isolation_and_no_target_mount(monkeypatch):
    from types import SimpleNamespace

    from testforge.core.config import load_settings
    from testforge.exec.environment import inspect_runtime

    commands = []

    def run(command, **kwargs):
        commands.append(command)
        return SimpleNamespace(
            stdout=json.dumps({"python": "3.12.10", "packages": {}, "marker_environment": {}})
        )

    monkeypatch.setattr("subprocess.run", run)
    assert inspect_runtime("sha256:controlled", load_settings())["python"] == "3.12.10"
    command = commands[0]
    assert command[command.index("--network") + 1] == "none"
    assert command[command.index("--memory") + 1] == "1024m"
    assert "--read-only" in command and "--rm" in command
    assert "--mount" not in command and "-v" not in command
    assert "sha256:controlled" in command


def test_runtime_probe_cleans_up_after_timeout(monkeypatch):
    import subprocess
    from types import SimpleNamespace

    from testforge.core.config import load_settings
    from testforge.exec.environment import inspect_runtime

    commands = []

    def run(command, **kwargs):
        commands.append(command)
        if command[1] == "run":
            raise subprocess.TimeoutExpired(command, 30)
        return SimpleNamespace(returncode=0)

    monkeypatch.setattr("subprocess.run", run)
    with pytest.raises(subprocess.TimeoutExpired):
        inspect_runtime("sha256:controlled", load_settings())
    assert commands[1][:3] == ["docker", "rm", "--force"]
    assert commands[1][-1] == commands[0][commands[0].index("--name") + 1]


def test_declared_pytest_version_and_required_plugin_checked(tmp_path):
    (tmp_path / "pytest.ini").write_text(
        "[pytest]\nminversion = 9.3\nrequired_plugins = pytest-example>=2\n"
    )
    project = inspect_project(tmp_path)
    problems = assess_environment(project, {"python": "3.12.10", "packages": {"pytest": "9.2"}})
    assert {p["name"] for p in problems} == {"pytest", "pytest-example"}
