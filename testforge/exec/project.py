"""Read static project declarations without importing or executing target code."""

import configparser
import shlex
import tomllib
from pathlib import Path
from typing import Any

from packaging.requirements import InvalidRequirement, Requirement
from packaging.specifiers import InvalidSpecifier, SpecifierSet
from packaging.utils import canonicalize_name
from packaging.version import InvalidVersion, Version


def inspect_project(root: Path) -> dict[str, Any]:
    """Resolve declarations, preserving uncertainty about dynamic and optional inputs."""
    result: dict[str, Any] = {
        "metadata_required": False,
        "requires_python": None,
        "package": {"enabled": False, "name": None, "version": None, "build_backend": None},
        "runtime_dependencies": [],
        "optional_dependencies": {},
        "build_dependencies": [],
        "requirements_files": {},
        "test_extras": [],
        "pytest_config": None,
        "pytest_testpaths": [],
        "warning_policy_present": False,
        "pytest_dependencies": [],
        "unresolved": [],
    }

    def read(name: str) -> str | None:
        path = root / name
        if path.is_symlink():
            raise ValueError(f"Project metadata {name} must not be a symlink")
        return path.read_text() if path.is_file() else None

    def dependencies(values: Any) -> list[dict[str, Any]]:
        if not isinstance(values, list) or not all(isinstance(v, str) for v in values):
            raise ValueError("Dependency declarations must be lists of requirement strings")
        rows = []
        for value in values:
            try:
                requirement = Requirement(value)
            except InvalidRequirement:
                raise ValueError("Invalid dependency declaration in project metadata") from None
            if requirement.extras:
                result["unresolved"].append("Dependency extras require isolated resolution")
            if requirement.url:
                result["unresolved"].append(
                    "Direct dependency references require preparation review"
                )
            rows.append(
                {
                    "name": requirement.name,
                    "specifier": str(requirement.specifier),
                    "marker": str(requirement.marker) if requirement.marker else None,
                    "extras": sorted(requirement.extras),
                    "direct_reference": requirement.url is not None,
                }
            )
        return rows

    def extra_groups(groups: dict[str, Any]) -> dict[str, Any]:
        normalized: dict[str, Any] = {}
        for name, values in groups.items():
            try:
                extra = canonicalize_name(name, validate=True)
            except ValueError:
                raise ValueError("Invalid optional dependency extra name") from None
            if extra in normalized:
                raise ValueError("Duplicate normalized optional extra names")
            normalized[extra] = dependencies(values)
        return normalized

    try:
        text = read("pyproject.toml")
        document = tomllib.loads(text) if text is not None else {}
        project = document.get("project", {})
        if not isinstance(project, dict):
            raise ValueError("Project metadata must contain a project table")
        result["requires_python"] = project.get("requires-python")
        result["runtime_dependencies"] = dependencies(project.get("dependencies", []))
        optional = project.get("optional-dependencies", {})
        if not isinstance(optional, dict):
            raise ValueError("Optional dependencies must be a table")
        normalized_optional = extra_groups(optional)
        result["optional_dependencies"] = normalized_optional
        result["test_extras"] = sorted(
            set(normalized_optional) & {"test", "tests", "testing", "dev"}
        )
        if result["test_extras"]:
            result["unresolved"].append("Test extras require an explicit preparation selection")
        if set(project.get("dynamic", [])) & {
            "name",
            "version",
            "dependencies",
            "optional-dependencies",
            "requires-python",
        }:
            result["metadata_required"] = True
            result["unresolved"].append(
                "Dynamic environment metadata requires isolated preparation"
            )
        build = document.get("build-system", {})
        if "build-system" in document and "requires" not in build:
            raise ValueError("Build-system requires must be declared")
        result["build_dependencies"] = dependencies(build.get("requires", []))
        legacy = (root / "setup.py").is_file() or (root / "setup.cfg").is_file()
        result["package"] = {
            "enabled": "project" in document or "build-system" in document or legacy,
            "name": project.get("name"),
            "version": project.get("version"),
            "build_backend": build.get("build-backend", "setuptools.build_meta:__legacy__"),
            "backend_path": build.get("backend-path", []),
        }
        if result["package"]["enabled"] and not build:
            result["build_dependencies"] = dependencies(["setuptools"])

        configs: dict[str, configparser.ConfigParser] = {}
        for name in ("setup.cfg", "tox.ini", "pytest.ini"):
            content = read(name)
            if content is not None:
                parser = configparser.ConfigParser(interpolation=None)
                parser.read_string(content)
                configs[name] = parser
        if (
            "project" not in document
            and "build-system" not in document
            and not (root / "setup.py").is_file()
            and "setup.cfg" in configs
            and not any(
                configs["setup.cfg"].has_section(section) for section in ("metadata", "options")
            )
        ):
            result["package"]["enabled"] = False
            result["build_dependencies"] = []
        if "project" not in document and "setup.cfg" in configs:
            cfg = configs["setup.cfg"]
            result["package"]["name"] = cfg.get("metadata", "name", fallback=None)
            result["package"]["version"] = cfg.get("metadata", "version", fallback=None)
            result["requires_python"] = cfg.get("options", "python_requires", fallback=None)
            result["runtime_dependencies"] = dependencies(
                [
                    line.strip()
                    for line in cfg.get("options", "install_requires", fallback="").splitlines()
                    if line.strip()
                ]
                if cfg.has_option("options", "install_requires")
                else []
            )
            if cfg.has_section("options.extras_require"):
                result["optional_dependencies"] = extra_groups(
                    {
                        name: [
                            line.strip()
                            for line in value.splitlines()
                            if line.strip() and not line.lstrip().startswith("#")
                        ]
                        for name, value in cfg.items("options.extras_require")
                    }
                )
                result["test_extras"] = sorted(
                    set(result["optional_dependencies"]) & {"test", "tests", "testing", "dev"}
                )
            # Empty first lines are normal for multiline INI values.
        if "project" not in document and result["package"]["enabled"]:
            result["metadata_required"] = True
        if "project" not in document and (root / "setup.py").exists():
            result["unresolved"].append("Legacy setup.py metadata requires isolated preparation")

        for name in ("requirements.txt", "requirements-dev.txt", "dev.requirements.txt"):
            if (root / name).is_symlink():
                result["unresolved"].append(
                    f"Symlinked dependency input {name} requires preparation"
                )
                continue
            content = read(name)
            if content is None:
                continue
            values = []
            for line in content.splitlines():
                line = line.strip()
                if not line or line.startswith("#"):
                    continue
                if line.startswith("-") or line.endswith("\\"):
                    result["unresolved"].append(f"Pip directives in {name} require preparation")
                    continue
                values.append(line.split(" #", 1)[0].strip())
            result["requirements_files"][name] = dependencies(values)

        selected: dict[str, Any] | None = None
        for name in (
            "pytest.toml",
            ".pytest.toml",
            "pytest.ini",
            ".pytest.ini",
            "pyproject.toml",
            "tox.ini",
            "setup.cfg",
        ):
            if name.startswith(".") and (root / name).exists():
                raise ValueError(
                    "Hidden pytest configuration requires supported copy-policy resolution"
                )
            if name == "pytest.toml":
                content = read(name)
                if content is not None:
                    selected = tomllib.loads(content).get("pytest", {})
            elif name == "pyproject.toml":
                tool = document.get("tool", {}).get("pytest")
                if isinstance(tool, dict):
                    selected = tool.get("ini_options", tool)
            elif name in configs:
                section = "tool:pytest" if name == "setup.cfg" else "pytest"
                if configs[name].has_section(section):
                    selected = dict(configs[name][section])
                elif name == "pytest.ini":
                    selected = {}
            if selected is not None:
                result["pytest_config"] = name
                break
        if selected is not None:
            paths = selected.get("testpaths", [])
            paths = shlex.split(paths) if isinstance(paths, str) else paths
            if not isinstance(paths, list) or not all(isinstance(p, str) for p in paths):
                raise ValueError("Pytest testpaths must be a list of paths")
            if any(Path(p).is_absolute() or ".." in Path(p).parts for p in paths):
                raise ValueError("Pytest testpaths must stay inside the repository")
            plugins = selected.get("required_plugins", [])
            plugins = shlex.split(plugins) if isinstance(plugins, str) else plugins
            minimum = selected.get("minversion")
            if minimum is not None:
                try:
                    minimum = str(Version(str(minimum)))
                except InvalidVersion:
                    raise ValueError("Invalid pytest minimum version") from None
                plugins = [*plugins, f"pytest>={minimum}"]
            result["pytest_dependencies"] = dependencies(plugins)
            if selected.get("required_plugins"):
                result["unresolved"].append("Required plugin activation needs isolated preflight")
            result["pytest_testpaths"] = paths
            result["warning_policy_present"] = bool(selected.get("filterwarnings"))
        package_name = result["package"]["name"]
        if package_name is not None:
            try:
                result["package"]["name"] = canonicalize_name(package_name, validate=True)
            except (ValueError, TypeError):
                raise ValueError("Invalid static project package name") from None
        constraint = result["requires_python"]
        if constraint is not None:
            if not isinstance(constraint, str):
                raise ValueError("requires-python must be a version constraint string")
            SpecifierSet(constraint)
    except (tomllib.TOMLDecodeError, configparser.Error, InvalidSpecifier, UnicodeError):
        raise ValueError("Invalid static project or pytest configuration") from None
    except (AttributeError, TypeError):
        raise ValueError("Unsupported structure in static project metadata") from None
    return result


def assess_environment(
    project: dict[str, Any], runtime: dict[str, Any], *, plan: dict[str, Any] | None = None
) -> list[dict[str, str]]:
    """Compare selected declarations against the measured target interpreter."""
    problems = []
    python = runtime["python"].split()[0]
    constraint = project["requires_python"]
    if constraint and not SpecifierSet(constraint).contains(python):
        problems.append(
            {
                "kind": "python_constraint",
                "name": "Python",
                "required": constraint,
                "installed": python,
            }
        )
    packages = {canonicalize_name(name): version for name, version in runtime["packages"].items()}
    environment = {
        "python_version": ".".join(python.split(".")[:2]),
        "python_full_version": python,
        **runtime.get("marker_environment", {}),
    }
    if plan is not None:
        requirements = [Requirement(raw) for raw in plan["requirements"]]
    else:
        requirements = [
            Requirement(
                row["name"] + row["specifier"] + ("; " + row["marker"] if row["marker"] else "")
            )
            for row in [*project["runtime_dependencies"], *project["pytest_dependencies"]]
            if not row["direct_reference"]
        ]
    active = [
        requirement
        for requirement in requirements
        if not requirement.marker or requirement.marker.evaluate(environment=environment)
    ]
    selected = {canonicalize_name(requirement.name) for requirement in active}
    for raw in plan["constraints"] if plan is not None else []:
        constraint_row = Requirement(raw)
        name = canonicalize_name(constraint_row.name)
        if (
            name in selected
            and name in packages
            and (
                not constraint_row.marker or constraint_row.marker.evaluate(environment=environment)
            )
        ):
            active.append(constraint_row)
    for requirement in active:
        version = packages.get(canonicalize_name(requirement.name))
        if version is None:
            problems.append(
                {
                    "kind": "missing_dependency",
                    "name": requirement.name,
                    "required": str(requirement.specifier),
                    "installed": "unavailable",
                }
            )
            continue
        try:
            matches = requirement.specifier.contains(Version(version))
        except InvalidVersion:
            matches = False
        if not matches:
            problems.append(
                {
                    "kind": "dependency_version",
                    "name": requirement.name,
                    "required": str(requirement.specifier),
                    "installed": version,
                }
            )
    return problems
