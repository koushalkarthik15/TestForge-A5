"""Store migration preserves old JSON and adds measured-evidence tables."""

import json
import sqlite3
from pathlib import Path

from testforge.store.db import RunStore


def test_v1_database_migrates_without_rewriting_records(tmp_path: Path) -> None:
    path = tmp_path / "run.sqlite"
    with sqlite3.connect(path) as db:
        db.executescript(
            "CREATE TABLE runs(run_id TEXT PRIMARY KEY,payload TEXT NOT NULL);"
            "PRAGMA user_version=1;"
        )
        db.execute(
            "INSERT INTO runs VALUES (?,?)", ("old", json.dumps({"mutation_status": "unavailable"}))
        )
    store = RunStore(path)
    assert store.connection.execute("PRAGMA user_version").fetchone()[0] == 2
    assert store.connection.execute("SELECT payload FROM runs").fetchone()[0] == json.dumps(
        {"mutation_status": "unavailable"}
    )
    store.save_evidence("mutants", "new", "f", "m", {"backend": "cosmic-ray"})
    assert (
        json.loads(store.connection.execute("SELECT payload FROM mutants").fetchone()[0])["backend"]
        == "cosmic-ray"
    )
    store.close()
