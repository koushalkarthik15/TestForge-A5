"""Keep full native IDs while materializing only the requested function's diffs."""

import runpy
import sys
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock


def test_bridge_skips_other_functions_before_mutating(monkeypatch, tmp_path):
    source = tmp_path / "sample.py"
    source.write_text("def f():\n    return 1\n")
    specs = [
        SimpleNamespace(
            operator_name="op",
            operator_args={},
            occurrence=i,
            start_pos=(line, 0),
            end_pos=(line, 1),
        )
        for i, line in enumerate((2, 20))
    ]
    database = Mock()
    database.work_items = [SimpleNamespace(mutations=[spec]) for spec in specs]
    work_db = Mock(return_value=database)
    work_db.Mode.open = "open"
    mutate = Mock(return_value="changed")
    monkeypatch.setitem(sys.modules, "cosmic_ray.config", SimpleNamespace(load_config=Mock()))
    monkeypatch.setitem(sys.modules, "cosmic_ray.mutating", SimpleNamespace(mutate_code=mutate))
    monkeypatch.setitem(
        sys.modules,
        "cosmic_ray.plugins",
        SimpleNamespace(get_distributor=Mock(), get_operator=Mock()),
    )
    monkeypatch.setitem(sys.modules, "cosmic_ray.work_db", SimpleNamespace(WorkDB=work_db))
    monkeypatch.setattr(sys, "argv", ["bridge.py", "discover", str(source), "1", "3"])
    monkeypatch.setattr(Path, "write_text", Mock())
    runpy.run_path("docker/mutation/bridge.py")
    assert mutate.call_count == 1
    assert mutate.call_args.args[2] == 0
