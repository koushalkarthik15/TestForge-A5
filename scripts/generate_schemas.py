"""Generate versioned contract documentation from Pydantic."""

import json
from pathlib import Path

from pydantic import BaseModel

from testforge.core.events import Event
from testforge.core.models import FunctionState


def main() -> None:
    """Write schemas; schema changes require a version change and migration."""
    dest = Path(__file__).resolve().parents[1] / "docs" / "schemas"
    dest.mkdir(parents=True, exist_ok=True)
    models: list[tuple[str, type[BaseModel]]] = [
        ("event-v4", Event),
        ("function-state-v5", FunctionState),
    ]
    for name, model in models:
        (dest / f"{name}.json").write_text(
            json.dumps(model.model_json_schema(), indent=2, sort_keys=True) + "\n"
        )


if __name__ == "__main__":
    main()
