"""Automatic scope follows package declarations while explicit utilities stay selectable."""

from testforge.analysis.scope import package_scope


def test_src_layout_uses_src_directory(tmp_path):
    (tmp_path / "src").mkdir()
    assert package_scope(tmp_path)["roots"] == ["src"]


def test_static_package_directory_overrides_layout(tmp_path):
    (tmp_path / "lib").mkdir()
    (tmp_path / "pyproject.toml").write_text('[tool.setuptools.packages.find]\nwhere=["lib"]\n')
    assert package_scope(tmp_path)["roots"] == ["lib"]


def test_flat_repository_reports_broad_scope(tmp_path):
    result = package_scope(tmp_path)
    assert result["roots"] == ["."]
    assert result["basis"] == "repository fallback"


def test_declared_root_package_excludes_tools(tmp_path):
    (tmp_path / "library").mkdir()
    (tmp_path / "tools").mkdir()
    (tmp_path / "pyproject.toml").write_text('[tool.setuptools]\npackages=["library"]\n')
    assert package_scope(tmp_path)["roots"] == ["library"]


def test_declared_module_scope(tmp_path):
    (tmp_path / "library.py").write_text("value = 1\n")
    (tmp_path / "pyproject.toml").write_text('[tool.setuptools]\npy-modules=["library"]\n')
    assert package_scope(tmp_path)["roots"] == ["library.py"]


def test_setup_cfg_lists_root_package(tmp_path):
    (tmp_path / "library").mkdir()
    (tmp_path / "setup.cfg").write_text("[options]\npackages =\n    library\n")
    assert package_scope(tmp_path)["roots"] == ["library"]
