"""Shared validation policy for persisted contracts."""

from pydantic import BaseModel, ConfigDict


class Contract(BaseModel):
    """Reject unknown fields and validate later assignment."""

    model_config = ConfigDict(extra="forbid", validate_assignment=True)
