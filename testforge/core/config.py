"""Load validated defaults and hash the exact effective configuration."""

import hashlib
import json
import re
from importlib.resources import files
from pathlib import Path
from typing import Annotated, Literal

import yaml
from packaging.utils import canonicalize_name
from pydantic import ConfigDict, Field, field_validator

from testforge.core.base import Contract

PositiveInt = Annotated[int, Field(gt=0, strict=True)]
UnitFloat = Annotated[float, Field(ge=0, le=1, allow_inf_nan=False)]


class Settings(Contract):
    """Settings from section 11.3; approved changes require recorded evidence."""

    model_config = ConfigDict(hide_input_in_errors=True)

    max_llm_calls: Annotated[int, Field(ge=1)] | None
    max_total_tokens: Annotated[int, Field(ge=1)] | None
    max_mutation_seconds: Annotated[float, Field(ge=0, allow_inf_nan=False)] | None
    llm_seed: Annotated[int, Field(ge=0)]
    llm_timeout_s: PositiveInt
    llm_max_output_tokens: PositiveInt
    llm_json_retries: Annotated[int, Field(ge=0, le=1)]
    llm_transport_retries: Annotated[int, Field(ge=0)]
    llm_backoff_base_s: PositiveInt
    llm_backoff_cap_s: PositiveInt
    top_n: PositiveInt
    preparation_install_target: bool = False
    preparation_extras: list[str] = Field(default_factory=list)
    preparation_requirement_files: list[str] | None = None
    preparation_timeout_s: PositiveInt = 120
    preparation_download_mb: PositiveInt = 256
    preparation_unpack_mb: PositiveInt = 512
    sandbox_memory_mb: PositiveInt
    sandbox_output_mb: PositiveInt
    churn_window_days: PositiveInt
    min_commits_for_churn: PositiveInt
    min_statements: PositiveInt
    context_token_cap: PositiveInt
    max_attempts: PositiveInt
    validity_reruns: PositiveInt
    test_timeout_s: PositiveInt
    mutation_backend: Literal["cosmic-ray", "mutmut", "inhouse"]
    mutation_error_fraction: UnitFloat
    mutant_cap: PositiveInt
    mutant_timeout_floor_s: PositiveInt
    mutant_timeout_multiplier: PositiveInt
    tau: UnitFloat
    plateau_cycles: PositiveInt
    repetition_similarity: UnitFloat
    llm_temperature: Annotated[float, Field(ge=0, le=2, allow_inf_nan=False)]

    @field_validator("preparation_extras")
    @classmethod
    def normalized_extras(cls, values: list[str]) -> list[str]:
        if any(not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._-]*", value) for value in values):
            raise ValueError("Test extras must be valid dependency extra names")
        return sorted({canonicalize_name(value) for value in values})

    @field_validator("preparation_requirement_files")
    @classmethod
    def relative_requirement_files(cls, values: list[str] | None) -> list[str] | None:
        if values is not None and any(
            not value or Path(value).is_absolute() or ".." in Path(value).parts or ":" in value
            for value in values
        ):
            raise ValueError("Requirement files must be relative repository paths")
        return list(dict.fromkeys(values)) if values is not None else None

    @property
    def config_hash(self) -> str:
        """Hash canonical effective values, independent of YAML key order."""
        canonical = json.dumps(self.model_dump(), sort_keys=True, separators=(",", ":"))
        return hashlib.sha256(canonical.encode()).hexdigest()


def load_settings(path: Path | None = None) -> Settings:
    """Load packaged defaults, then optional file overrides. No reason codes."""
    defaults = files("testforge.core").joinpath("defaults.yaml").read_text()
    data = yaml.safe_load(defaults)
    if path is not None:
        overrides = yaml.safe_load(path.read_text())
        if not isinstance(overrides, dict):
            raise ValueError("Configuration must be a YAML mapping")
        data.update(overrides)
    return Settings.model_validate(data)
