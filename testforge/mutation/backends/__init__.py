"""Explicit backend dispatch; certification remains a separate execution gate."""

from collections.abc import Callable
from typing import TYPE_CHECKING

from testforge.mutation.runner import BACKEND_VERSIONS, MutationRunner

if TYPE_CHECKING:
    from testforge.mutation.container import WarmContainer


def backend_version(name: str) -> str:
    try:
        return BACKEND_VERSIONS[name]
    except KeyError as error:
        raise ValueError(f"Unknown mutation backend: {name}") from error


def create_backend(name: str, sandbox: "WarmContainer") -> MutationRunner:
    from testforge.mutation.backends.cosmic_ray import CosmicRay
    from testforge.mutation.backends.inhouse import Inhouse
    from testforge.mutation.backends.mutmut import Mutmut

    backend_version(name)
    runners: dict[str, Callable[[WarmContainer], MutationRunner]] = {
        "cosmic-ray": CosmicRay,
        "mutmut": Mutmut,
        "inhouse": Inhouse,
    }
    return runners[name](sandbox)
