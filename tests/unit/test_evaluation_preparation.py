"""Target preparation adds distribution build products without editing original files."""

import hashlib
import zipfile
from pathlib import Path

import pytest

from testforge.eval.preparation import prepare_humanize


def test_preparation_preserves_upstream_and_imports_only_missing_build_outputs(
    tmp_path: Path,
) -> None:
    original = tmp_path / "upstream"
    (original / "src/humanize").mkdir(parents=True)
    (original / "src/humanize/number.py").write_text("original source")
    wheel = tmp_path / "humanize.whl"
    with zipfile.ZipFile(wheel, "w") as archive:
        archive.writestr("humanize/number.py", "must never replace target source")
        archive.writestr("humanize/_version.py", '__version__="4.16.0"')
        archive.writestr("humanize/locale/fr/LC_MESSAGES/humanize.mo", b"catalog")
    digest = hashlib.sha256(wheel.read_bytes()).hexdigest()
    prepared = tmp_path / "prepared"
    manifest = prepare_humanize(original, prepared, wheel, digest)
    assert (prepared / "src/humanize/number.py").read_text() == "original source"
    assert not (original / "src/humanize/_version.py").exists()
    assert len(manifest["build_products"]) == 2
    assert manifest["original_unchanged"]


def test_distribution_hash_mismatch_fails_before_creating_target(tmp_path: Path) -> None:
    wheel = tmp_path / "bad.whl"
    wheel.write_bytes(b"wrong download")
    with pytest.raises(ValueError, match="hash"):
        prepare_humanize(tmp_path / "source", tmp_path / "target", wheel, "0" * 64)
    assert not (tmp_path / "target").exists()
