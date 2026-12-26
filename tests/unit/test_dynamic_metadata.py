"""Dynamic metadata is target-environment evidence, never host setup execution."""

import json

import pytest
from packaging.markers import default_environment

from testforge.exec.metadata import merge_metadata, parse_metadata
from testforge.exec.preparation import preparation_plan
from testforge.exec.project import inspect_project


def runtime():
    return {
        "python": "3.12.1",
        "packages": {},
        "marker_environment": {
            **default_environment(),
            "sys_platform": "linux",
            "python_version": "3.12",
            "python_full_version": "3.12.1",
        },
    }


def test_metadata_resolves_target_markers_and_selected_extras(tmp_path):
    (tmp_path / "setup.py").write_text("raise RuntimeError('NEVER HOST EXECUTE')")
    metadata = parse_metadata(
        """Metadata-Version: 2.3
Name: Example_Pkg
Version: 1.2
Requires-Python: >=3.11
Provides-Extra: Test_Tools
Requires-Dist: base>=2; sys_platform == "linux"
Requires-Dist: windows-only; sys_platform == "win32"
Requires-Dist: helper[feature]>=1; extra == "test-tools" and python_version >= "3.12"

""",
        runtime(),
    )
    project = merge_metadata(inspect_project(tmp_path), metadata, "proof")
    plan = preparation_plan(tmp_path, project, extras=["test-tools"])
    assert project["package"]["name"] == "example-pkg"
    assert project["package"]["version"] == "1.2"
    assert project["requires_python"] == ">=3.11"
    assert plan["requirements"] == ["base>=2", "helper[feature]>=1"]
    assert not plan["blockers"]
    assert plan["metadata_identity"] == "proof"


@pytest.mark.parametrize(
    "headers",
    [
        "Name: x\n",
        "Name: x\nVersion: invalid!\n",
        "Name: x\nName: y\nVersion: 1\n",
        "Name: ../x\nVersion: 1\n",
    ],
)
def test_invalid_core_metadata_fails_closed(headers):
    with pytest.raises(ValueError):
        parse_metadata(headers, runtime())


def test_direct_references_are_redacted_and_block_selected_only(tmp_path):
    (tmp_path / "setup.py").write_text("# legacy")
    metadata = parse_metadata(
        """Name: example
Version: 1
Provides-Extra: private
Requires-Dist: private @ https://user:secret@example.org/pkg.whl ; extra == "private"
""",
        runtime(),
    )
    project = merge_metadata(inspect_project(tmp_path), metadata, "proof")
    assert "secret" not in json.dumps(project)
    assert not preparation_plan(tmp_path, project)["blockers"]
    assert preparation_plan(tmp_path, project, extras=["private"])["blockers"]


def test_dynamic_extras_are_deferred_until_discovery(tmp_path):
    (tmp_path / "pyproject.toml").write_text(
        '[project]\nname="x"\ndynamic=["version", "optional-dependencies"]\n'
    )
    project = inspect_project(tmp_path)
    assert project["metadata_required"]
    assert preparation_plan(tmp_path, project, extras=["tests"])["blockers"]


def test_legacy_named_setup_still_requires_discovery(tmp_path):
    (tmp_path / "setup.py").write_text("# deps may be dynamic")
    (tmp_path / "setup.cfg").write_text("[metadata]\nname = example\nversion = 1\n")
    assert preparation_plan(tmp_path, inspect_project(tmp_path))["blockers"]


def fake_discovery(monkeypatch, module, calls):
    def discover(target, image, output, settings, project, *, operation="metadata"):
        calls.append((operation, image))
        if operation == "requirements":
            return {"status": "ok", "requirements": []}
        return {"status": "ok", "metadata": "Name: example\nVersion: 1\nRequires-Dist: six>=1\n"}

    monkeypatch.setattr(module, "discover_metadata", discover)


def test_metadata_cache_replay_has_no_acquisition_and_invalidates_source(tmp_path, monkeypatch):
    from testforge.core.config import load_settings
    from testforge.exec import metadata_preparation as module

    target = tmp_path / "repo"
    target.mkdir()
    (target / "setup.py").write_text("# do not execute")
    project = inspect_project(target)
    measured = runtime()
    measured["packages"] = {"setuptools": "77"}
    calls = []
    fake_discovery(monkeypatch, module, calls)
    monkeypatch.setattr(
        module, "acquire_wheels", lambda *a, **kw: pytest.fail("unexpected download")
    )
    first = module.prepare_metadata(
        target,
        project,
        "sha256:base",
        measured,
        tmp_path / "first",
        load_settings(),
        mode="live-record",
    )
    assert first["runtime_dependencies"][0]["name"] == "six"
    assert calls == [("requirements", "sha256:base"), ("metadata", "sha256:base")]
    calls.clear()
    replay = module.prepare_metadata(
        target,
        project,
        "sha256:base",
        measured,
        tmp_path / "replay",
        load_settings(),
        mode="replay",
    )
    assert replay == first
    assert not calls
    (target / "setup.py").write_text("# changed")
    with pytest.raises(ValueError, match="Replay"):
        module.prepare_metadata(
            target,
            project,
            "sha256:base",
            measured,
            tmp_path / "changed",
            load_settings(),
            mode="replay",
        )
    assert not calls


def test_declared_and_hook_build_requirements_reuse_acquisition_and_images(tmp_path, monkeypatch):
    from testforge.core.config import load_settings
    from testforge.exec import metadata_preparation as module

    target = tmp_path / "repo"
    target.mkdir()
    (target / "setup.py").write_text("# legacy")
    calls = []

    def acquire(plan, image, output, settings):
        calls.append(("acquire", plan["requirements"], image))

    def build(acquisition, output, settings, **kwargs):
        number = len([row for row in calls if row[0] == "build"]) + 1
        calls.append(("build", number))
        measured = runtime()
        measured["packages"] = {"setuptools": "77", "wheel": "1"}
        return {"image_id": f"sha256:build{number}", "runtime": measured}

    def discover(target, image, output, settings, project, *, operation="metadata"):
        calls.append((operation, image))
        return (
            {"requirements": ["wheel>=1"]}
            if operation == "requirements"
            else {"metadata": "Name: example\nVersion: 1\n"}
        )

    monkeypatch.setattr(module, "acquire_wheels", acquire)
    monkeypatch.setattr(module, "build_prepared_image", build)
    monkeypatch.setattr(module, "discover_metadata", discover)
    result = module.prepare_metadata(
        target,
        inspect_project(target),
        "sha256:base",
        runtime(),
        tmp_path / "out",
        load_settings(),
        mode="live-record",
    )
    assert result["package"]["name"] == "example"
    # The hook runs after declared requirements are installed; its extra requirement
    # is already satisfied in this mock measured image and needs no second build.
    assert calls == [
        ("acquire", ["setuptools"], "sha256:base"),
        ("build", 1),
        ("requirements", "sha256:build1"),
        ("metadata", "sha256:build1"),
    ]


def test_active_hook_direct_reference_never_reaches_acquisition(tmp_path, monkeypatch):
    from testforge.core.config import load_settings
    from testforge.exec import metadata_preparation as module

    target = tmp_path / "repo"
    target.mkdir()
    (target / "setup.py").write_text("# legacy")
    measured = runtime()
    measured["packages"] = {"setuptools": "77"}
    monkeypatch.setattr(
        module,
        "discover_metadata",
        lambda *a, **kw: {"requirements": ["x @ https://user:secret@example.org/x.whl"]},
    )
    monkeypatch.setattr(
        module, "acquire_wheels", lambda *a, **kw: pytest.fail("unsafe acquisition")
    )
    with pytest.raises(ValueError):
        module.prepare_metadata(
            target,
            inspect_project(target),
            "sha256:base",
            measured,
            tmp_path / "out",
            load_settings(),
            mode="live-record",
        )
    assert "secret" not in (tmp_path / "out/metadata-preparation.json").read_text()
