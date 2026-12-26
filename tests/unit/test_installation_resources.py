"""Installed execution resolves bundled resources without a source checkout."""

import pytest

from testforge.core import resources


def test_checkout_resources_are_preferred():
    path = resources.resource_path("tests/mutation/test_container_contract.py")
    assert path.is_file()
    assert path.parent.name == "mutation"


def test_installed_resources_use_bundled_files(tmp_path, monkeypatch):
    package = tmp_path / "site/testforge"
    path = package / "_resources/docs/verification/cosmic-ray-enablement.json"
    path.parent.mkdir(parents=True)
    path.write_text("controlled receipt")
    monkeypatch.setattr(resources, "__file__", str(package / "core/resources.py"))
    assert resources.resource_path("docs/verification/cosmic-ray-enablement.json") == path


@pytest.mark.parametrize("name", ["../outside", "/absolute"])
def test_resource_paths_stay_inside_installation(name):
    with pytest.raises(ValueError, match="relative"):
        resources.resource_path(name)


def test_missing_resource_has_actionable_error(tmp_path, monkeypatch):
    monkeypatch.setattr(resources, "__file__", str(tmp_path / "testforge/core/resources.py"))
    with pytest.raises(RuntimeError, match="Reinstall"):
        resources.resource_path("tests/mutation/test_container_contract.py")
