"""Versioned local SQLite run/event/attempt records, separate from LangGraph checkpoints."""

import json
import sqlite3
from pathlib import Path
from typing import Any


class RunStore:
    """Persist credential-free JSON records with bound SQL parameters."""

    def __init__(self, path: Path):
        self.connection = sqlite3.connect(path)
        version = self.connection.execute("PRAGMA user_version").fetchone()[0]
        if version not in (0, 1, 2):
            raise ValueError("Unsupported run database version")
        self.connection.executescript("""
            CREATE TABLE IF NOT EXISTS runs (run_id TEXT PRIMARY KEY, payload TEXT NOT NULL);
            CREATE TABLE IF NOT EXISTS functions
                (run_id TEXT, function_id TEXT, payload TEXT NOT NULL,
                 PRIMARY KEY(run_id,function_id));
            CREATE TABLE IF NOT EXISTS attempts
                (run_id TEXT, function_id TEXT, attempt_id TEXT, payload TEXT NOT NULL,
                 PRIMARY KEY(run_id,function_id,attempt_id));
            CREATE TABLE IF NOT EXISTS events
                (id INTEGER PRIMARY KEY, run_id TEXT, payload TEXT NOT NULL);
            CREATE TABLE IF NOT EXISTS llm_calls
                (id INTEGER PRIMARY KEY, run_id TEXT, function_id TEXT, payload TEXT NOT NULL);
            PRAGMA user_version=2;
        """)

        for table in (
            "mutants",
            "tests",
            "failures",
            "risk_factors",
            "metrics_function",
            "metrics_run",
        ):
            self.connection.execute(
                f"CREATE TABLE IF NOT EXISTS {table} "
                "(run_id TEXT,function_id TEXT,row_key TEXT,payload TEXT NOT NULL,"
                "PRIMARY KEY(run_id,function_id,row_key))"
            )
        self.connection.commit()

    def save_evidence(
        self, table: str, run_id: str, function_id: str, row_key: str, payload: Any
    ) -> None:
        """Only fixed evidence tables can be addressed; values are always bound."""
        if table not in {
            "mutants",
            "tests",
            "failures",
            "risk_factors",
            "metrics_function",
            "metrics_run",
        }:
            raise ValueError("Unsupported evidence table")
        with self.connection:
            self.connection.execute(
                f"INSERT OR REPLACE INTO {table} VALUES (?,?,?,?)",
                (run_id, function_id, row_key, json.dumps(payload, sort_keys=True)),
            )

    def save(
        self,
        table: str,
        run_id: str,
        payload: Any,
        function_id: str | None = None,
        attempt_id: str | None = None,
    ) -> None:
        """Use a fixed table allowlist; no target/model content becomes SQL syntax."""
        data = json.dumps(payload, sort_keys=True)
        queries = {
            "runs": ("INSERT OR REPLACE INTO runs VALUES (?,?)", (run_id, data)),
            "functions": (
                "INSERT OR REPLACE INTO functions VALUES (?,?,?)",
                (run_id, function_id, data),
            ),
            "attempts": (
                "INSERT OR REPLACE INTO attempts VALUES (?,?,?,?)",
                (run_id, function_id, attempt_id, data),
            ),
            "events": ("INSERT INTO events(run_id,payload) VALUES (?,?)", (run_id, data)),
            "llm_calls": (
                "INSERT INTO llm_calls(run_id,function_id,payload) VALUES (?,?,?)",
                (run_id, function_id, data),
            ),
        }
        if table not in queries:
            raise ValueError("Unsupported persistence table")
        query, args = queries[table]
        with self.connection:
            self.connection.execute(query, args)

    def close(self) -> None:
        self.connection.close()
