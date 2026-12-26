"""Persistent compatible kill evidence; rejected candidates never enter the matrix."""

import hashlib
import json
import sqlite3
from pathlib import Path


def compatibility_key(
    source_hash: str,
    existing_tests_hash: str,
    backend: str,
    version: str,
    operators_hash: str,
    seed: int,
    cap: int,
    *,
    image_id: str | None = None,
) -> str:
    """Bind reusable evidence to source, existing suite and mutation configuration."""
    values: list[str | int] = [
        source_hash,
        existing_tests_hash,
        backend,
        version,
        operators_hash,
        seed,
        cap,
    ]
    if image_id is not None:
        values.append(image_id)
    return hashlib.sha256(json.dumps(values).encode()).hexdigest()


class KillMatrix:
    """Only accepted tests present in the effective suite can justify cached kills."""

    def __init__(self, path: Path) -> None:
        self.connection = sqlite3.connect(path)
        version = self.connection.execute("PRAGMA user_version").fetchone()[0]
        if version not in (0, 1):
            self.connection.close()
            raise ValueError("Unsupported kill-matrix version")
        self.connection.executescript("""CREATE TABLE IF NOT EXISTS kills
            (compatibility TEXT, mutant_key TEXT, test_hash TEXT, node_id TEXT,
             PRIMARY KEY(compatibility,mutant_key,test_hash)); PRAGMA user_version=1;""")

    def record(
        self, compatibility: str, mutant_key: str, test_hash: str, node_id: str, *, accepted: bool
    ) -> None:
        """Candidate evidence remains provisional until test acceptance."""
        if accepted:
            with self.connection:
                self.connection.execute(
                    "INSERT OR REPLACE INTO kills VALUES (?,?,?,?)",
                    (compatibility, mutant_key, test_hash, node_id),
                )

    def lookup(self, compatibility: str, mutant_key: str, selected_hashes: set[str]) -> str | None:
        """Changed or absent tests cannot supply a kill."""
        rows = self.connection.execute(
            "SELECT test_hash,node_id FROM kills WHERE "
            "compatibility=? AND mutant_key=? ORDER BY node_id",
            (compatibility, mutant_key),
        ).fetchall()
        return next((str(node) for digest, node in rows if digest in selected_hashes), None)

    def close(self) -> None:
        self.connection.close()


class MutantSetCache:
    """Hash-checked native discovery database and normalized capped-set cache."""

    def __init__(self, directory: Path) -> None:
        self.directory = directory
        directory.mkdir(parents=True, exist_ok=True)

    def get(self, key: str) -> tuple[list[dict[str, object]], bytes] | None:
        path = self.directory / (key + ".json")
        database = self.directory / (key + ".sqlite")
        if not path.exists() or not database.exists():
            return None
        data = json.loads(path.read_text())
        content = database.read_bytes()
        if hashlib.sha256(content).hexdigest() != data["database_hash"]:
            raise ValueError("Corrupt mutant-set cache")
        return data["mutants"], content

    def put(self, key: str, mutants: list[dict[str, object]], database: bytes) -> None:
        (self.directory / (key + ".sqlite")).write_bytes(database)
        (self.directory / (key + ".json")).write_text(
            json.dumps({"database_hash": hashlib.sha256(database).hexdigest(), "mutants": mutants})
        )
