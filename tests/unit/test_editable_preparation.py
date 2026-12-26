"""Packaged targets require source-bound editable environments and explicit extras."""

import pytest

from testforge.core.config import load_settings
from testforge.exec.preparation import preparation_plan
from testforge.exec.project import inspect_project


def packaged(root):
    (root / "pyproject.toml").write_text("""[project]
name = "example-project"
version = "1.0"
dependencies = []
[project.optional-dependencies]
test = ["boltons==25.0.0"]
[build-system]
requires = ["setuptools==77.0.3", "wheel==0.45.1"]
build-backend = "setuptools.build_meta"
""")
    (root / "module.py").write_text("def f():\n    return 1\n")


def test_packaged_plan_includes_build_dependencies_and_source_hashes(tmp_path):
    packaged(tmp_path)
    value = preparation_plan(
        tmp_path, inspect_project(tmp_path), extras=["test"], install_target=True
    )
    assert value["package"]["enabled"] is True
    assert value["package"]["name"] == "example-project"
    assert {"setuptools==77.0.3", "wheel==0.45.1", "boltons==25.0.0"} <= set(value["requirements"])
    assert "module.py" in value["source_hashes"]


def test_source_changes_invalidate_editable_plan(tmp_path):
    packaged(tmp_path)
    first = preparation_plan(tmp_path, inspect_project(tmp_path), install_target=True)
    (tmp_path / "module.py").write_text("def f():\n    return 2\n")
    assert (
        preparation_plan(tmp_path, inspect_project(tmp_path), install_target=True)["identity"]
        != first["identity"]
    )


def test_module_only_pytest_config_does_not_require_package_install(tmp_path):
    (tmp_path / "pyproject.toml").write_text('[tool.pytest.ini_options]\ntestpaths=["checks"]\n')
    value = preparation_plan(tmp_path, inspect_project(tmp_path), install_target=True)
    assert value["package"]["enabled"] is False


def test_selection_settings_are_normalized_and_backward_readable(tmp_path):
    config = tmp_path / "settings.yaml"
    config.write_text(
        "preparation_extras: [Test_Tools, test-tools]\n"
        "preparation_requirement_files: [requirements-dev.txt]\n"
    )
    settings = load_settings(config)
    assert settings.preparation_extras == ["test-tools"]
    assert settings.preparation_requirement_files == ["requirements-dev.txt"]
    assert load_settings().preparation_extras == []


def test_unsafe_requirements_selection_is_rejected(tmp_path):
    config = tmp_path / "settings.yaml"
    config.write_text("preparation_requirement_files: [../outside.txt]\n")
    with pytest.raises(ValueError):
        load_settings(config)


def test_planned_extra_dependencies_are_checked(tmp_path):
    from testforge.exec.project import assess_environment

    packaged(tmp_path)
    project = inspect_project(tmp_path)
    value = preparation_plan(tmp_path, project, extras=["test"], install_target=True)
    problems = assess_environment(project, {"python": "3.12.16", "packages": {}}, plan=value)
    assert "boltons" in {row["name"] for row in problems}


def test_duplicate_normalized_extras_are_rejected(tmp_path):
    (tmp_path / "pyproject.toml").write_text("""[project.optional-dependencies]
Test_Tools = []
test-tools = []
""")
    with pytest.raises(ValueError, match="Duplicate"):
        inspect_project(tmp_path)


def test_wheel_expansion_is_bounded(tmp_path):
    import zipfile

    from testforge.exec.editable import validate_expansion

    with zipfile.ZipFile(tmp_path / "demo.whl", "w", compression=zipfile.ZIP_DEFLATED) as archive:
        archive.writestr("large.txt", "x" * 4096)
    with pytest.raises(ValueError, match="budget"):
        validate_expansion(tmp_path, 0)


def test_editable_prefix_archive_rejects_path_escape(tmp_path):
    import io
    import tarfile

    from testforge.exec.editable import validate_install_archive

    path = tmp_path / "artifact.tar"
    with tarfile.open(path, "w") as archive:
        info = tarfile.TarInfo("../escape")
        info.size = 1
        archive.addfile(info, io.BytesIO(b"x"))
    with pytest.raises(ValueError, match="Unsafe"):
        validate_install_archive(path, 1)


def test_editable_prefix_archive_rejects_links(tmp_path):
    import tarfile

    from testforge.exec.editable import validate_install_archive

    path = tmp_path / "artifact.tar"
    with tarfile.open(path, "w") as archive:
        info = tarfile.TarInfo("lib/link")
        info.type = tarfile.SYMTYPE
        info.linkname = "/etc/passwd"
        archive.addfile(info)
    with pytest.raises(ValueError, match="type|permissions"):
        validate_install_archive(path, 1)


def test_static_setup_cfg_extras_are_available(tmp_path):
    (tmp_path / "setup.cfg").write_text("""[metadata]
name = example-project
version = 1.0
[options.extras_require]
test =
    boltons==25.0.0
""")
    value = preparation_plan(
        tmp_path, inspect_project(tmp_path), extras=["test"], install_target=True
    )
    assert value["package"]["enabled"] is True
    assert value["selected_extras"] == ["test"]
    assert "boltons==25.0.0" in value["requirements"]


def test_settings_errors_do_not_echo_credential_urls(tmp_path):
    config = tmp_path / "settings.yaml"
    config.write_text(
        'preparation_requirement_files: ["https://user:private-token@example.com/req.txt"]\n'
    )
    with pytest.raises(ValueError) as error:
        load_settings(config)
    assert "private-token" not in str(error.value)


def test_pytest_only_setup_cfg_is_not_a_packaged_target(tmp_path):
    (tmp_path / "setup.cfg").write_text("[tool:pytest]\ntestpaths = checks\n")
    value = preparation_plan(tmp_path, inspect_project(tmp_path), install_target=True)
    assert value["package"]["enabled"] is False


def test_cli_selection_uses_validated_settings():
    import argparse

    from testforge.cli.interactive import apply_preparation_selection

    args = argparse.Namespace(
        preparation_install_target=True,
        preparation_extras=["Test_Tools"],
        preparation_requirement_files=["requirements-dev.txt"],
    )
    value = apply_preparation_selection(load_settings(), args)
    assert value.preparation_install_target is True
    assert value.preparation_extras == ["test-tools"]
    assert value.preparation_requirement_files == ["requirements-dev.txt"]


def test_invalid_cli_selection_does_not_echo_private_url():
    import argparse

    from testforge.cli.interactive import apply_preparation_selection

    args = argparse.Namespace(
        preparation_extras=None,
        preparation_install_target=None,
        preparation_requirement_files=["https://user:private-token@example.com/req"],
    )
    with pytest.raises(ValueError) as error:
        apply_preparation_selection(load_settings(), args)
    assert "private-token" not in str(error.value)
