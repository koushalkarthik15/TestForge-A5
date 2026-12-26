"""Bundle maintained certification inputs into installed distributions."""

from pathlib import Path
from shutil import copy2, copytree, ignore_patterns

from setuptools import setup
from setuptools.command.build_py import build_py


class BuildWithResources(build_py):
    def run(self):
        super().run()
        root = Path(__file__).resolve().parent
        output = Path(self.build_lib) / "testforge/_resources"
        for name in ("docker/mutation", "demo_repo/demo"):
            copytree(
                root / name,
                output / name,
                dirs_exist_ok=True,
                ignore=ignore_patterns("__pycache__", "*.pyc"),
            )
        for name in (
            "tests/mutation/test_container_contract.py",
            "tests/mutation/test_optional_container.py",
            "demo_repo/tests/test_baseline.py",
            "demo_repo/pyproject.toml",
            "docs/verification/cosmic-ray-enablement.json",
            "docs/verification/mutmut-enablement.json",
            "docs/verification/inhouse-enablement.json",
        ):
            target = output / name
            target.parent.mkdir(parents=True, exist_ok=True)
            copy2(root / name, target)


setup(cmdclass={"build_py": BuildWithResources})
