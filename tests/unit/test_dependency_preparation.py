"""Dependency preparation must resolve declared inputs without weakening them."""

import json

import pytest

from testforge.exec.preparation import preparation_plan
from testforge.exec.project import inspect_project


def plan(root, **kwargs):
    return preparation_plan(root, inspect_project(root), **kwargs)


def test_recursive_requirements_and_constraints_are_preserved(tmp_path):
    (tmp_path / "requirements.txt").write_text("-r requirements/base.txt\n-c constraints.txt\n")
    (tmp_path / "requirements").mkdir()
    (tmp_path / "requirements/base.txt").write_text("alpha>=1\n")
    (tmp_path / "constraints.txt").write_text("alpha<3\n")
    value = plan(tmp_path)
    assert value["requirements"] == ["alpha>=1"]
    assert value["constraints"] == ["alpha<3"]
    assert set(value["input_hashes"]) == {
        "requirements.txt",
        "requirements/base.txt",
        "constraints.txt",
    }
    assert not value["blockers"]


def test_conflicting_requirement_constraints_fail(tmp_path):
    (tmp_path / "requirements.txt").write_text("alpha==3\n-c constraints.txt\n")
    (tmp_path / "constraints.txt").write_text("alpha<2\n")
    value = plan(tmp_path)
    assert any("alpha" in reason for reason in value["blockers"])


def test_extra_selection_is_explicit_and_hashed(tmp_path):
    (tmp_path / "pyproject.toml").write_text("""
[project]
dependencies = ["alpha>=1"]
[project.optional-dependencies]
test = ["beta==2"]
""")
    plain = plan(tmp_path)
    selected = plan(tmp_path, extras=["test"])
    assert plain["requirements"] == ["alpha>=1"]
    assert selected["requirements"] == ["alpha>=1", "beta==2"]
    assert plain["identity"] != selected["identity"]
    with pytest.raises(ValueError, match="Unknown"):
        plan(tmp_path, extras=["missing"])


def test_include_cycle_is_an_actionable_blocker(tmp_path):
    (tmp_path / "requirements.txt").write_text("-r other.txt\n")
    (tmp_path / "other.txt").write_text("-r requirements.txt\n")
    assert any("cycle" in reason for reason in plan(tmp_path)["blockers"])


@pytest.mark.parametrize("reference", ["../outside.txt", "/tmp/outside.txt"])
def test_includes_cannot_escape_repository(tmp_path, reference):
    (tmp_path / "requirements.txt").write_text("-r " + reference + "\n")
    assert any("inside" in reason for reason in plan(tmp_path)["blockers"])


def test_symlink_include_is_not_read(tmp_path):
    (tmp_path / ".env").write_text("DO_NOT_READ=secret-value")
    (tmp_path / "requirements.txt").write_text("-r linked.txt\n")
    (tmp_path / "linked.txt").symlink_to(tmp_path / ".env")
    value = plan(tmp_path)
    assert value["blockers"]
    assert "secret-value" not in json.dumps(value)


def test_url_credentials_and_unsupported_pip_flags_are_not_stored(tmp_path):
    (tmp_path / "requirements.txt").write_text(
        "--index-url https://user:secret-value@example.com/simple\n"
        "alpha @ https://user:another-secret@example.com/pkg.whl\n"
    )
    value = plan(tmp_path)
    assert value["blockers"]
    assert "secret-value" not in json.dumps(value)
    assert "another-secret" not in json.dumps(value)


def test_constraints_do_not_install_undeclared_packages(tmp_path):
    (tmp_path / "requirements.txt").write_text("alpha==1\n-c constraints.txt\n")
    (tmp_path / "constraints.txt").write_text("unrelated==3\n")
    value = plan(tmp_path)
    assert value["requirements"] == ["alpha==1"]
    assert value["constraints"] == ["unrelated==3"]


def test_input_change_invalidates_preparation_identity(tmp_path):
    (tmp_path / "requirements.txt").write_text("alpha==1\n")
    first = plan(tmp_path)
    (tmp_path / "requirements.txt").write_text("alpha==2\n")
    assert first["identity"] != plan(tmp_path)["identity"]


def test_duplicate_include_has_stable_unique_output(tmp_path):
    (tmp_path / "requirements.txt").write_text("-r base.txt\n-r base.txt\n")
    (tmp_path / "base.txt").write_text("alpha==1\n")
    assert plan(tmp_path)["requirements"] == ["alpha==1"]


def test_toolchain_version_conflict_is_preserved(tmp_path):
    (tmp_path / "requirements.txt").write_text("pytest<8\n")
    value = plan(tmp_path, toolchain={"pytest": "9.2.0"})
    assert value["toolchain_constraints"] == ["pytest==9.2.0"]
    assert any("pytest" in reason for reason in value["blockers"])


def test_unrelated_conflicting_constraints_do_not_block(tmp_path):
    (tmp_path / "requirements.txt").write_text("alpha==1\n-c constraints.txt\n")
    (tmp_path / "constraints.txt").write_text("unused==1\nunused==2\n")
    assert not plan(tmp_path)["blockers"]


def test_include_comments_and_valid_parent_reference(tmp_path):
    (tmp_path / "requirements").mkdir()
    (tmp_path / "requirements.txt").write_text("-r requirements/test.txt # test inputs\n")
    (tmp_path / "requirements/test.txt").write_text("-r ../base.txt\n")
    (tmp_path / "base.txt").write_text("alpha==1\n")
    assert plan(tmp_path)["requirements"] == ["alpha==1"]


def test_readiness_records_recursive_input_identity(tmp_path):
    from testforge.core.config import load_settings
    from testforge.exec.readiness import Readiness

    target = tmp_path / "repo"
    target.mkdir()
    (target / "requirements.txt").write_text("-r base.txt\n")
    (target / "base.txt").write_text("alpha==1\n")
    value = Readiness(target, tmp_path / "out", load_settings())
    stored = json.loads(value.path.read_text())
    assert stored["preparation"]["requirements"] == ["alpha==1"]
    assert stored["preparation"]["identity"]
    assert stored["preparation"]["resolution"].startswith("unavailable")
