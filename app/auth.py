"""Team storage and authentication.

Teams live in SQLite. Only SHA-256 hashes of API keys are stored, never
plaintext. Two demo teams are seeded on first startup with small budgets
and clearly marked demo keys. Never log a key.
"""

import hashlib
import secrets
import sqlite3
import threading
from datetime import datetime, timezone

DEMO_TEAMS = [
    {"name": "Demo Alpha", "key": "demo-alpha-key", "budget_tokens": 100000, "budget_period": "monthly"},
    {"name": "Demo Beta", "key": "demo-beta-key", "budget_tokens": 50000, "budget_period": "monthly"},
]


def hash_key(key: str) -> str:
    return hashlib.sha256(key.encode("utf-8")).hexdigest()


class GatewayDB:
    """Thread safe SQLite store for teams and usage."""

    def __init__(self, path: str):
        self.path = path
        self._lock = threading.Lock()
        self._conn = sqlite3.connect(path, check_same_thread=False)
        self._conn.row_factory = sqlite3.Row
        self.init()

    def init(self) -> None:
        with self._lock:
            self._conn.executescript(
                """
                CREATE TABLE IF NOT EXISTS teams (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    name TEXT NOT NULL,
                    api_key_hash TEXT NOT NULL UNIQUE,
                    budget_tokens INTEGER NOT NULL,
                    budget_period TEXT NOT NULL DEFAULT 'monthly',
                    rate_refill REAL,
                    rate_burst INTEGER,
                    created_at TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS usage (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    team_id INTEGER NOT NULL,
                    model TEXT NOT NULL,
                    provider TEXT NOT NULL,
                    prompt_tokens INTEGER NOT NULL,
                    completion_tokens INTEGER NOT NULL,
                    cost_usd REAL NOT NULL,
                    timestamp TEXT NOT NULL
                );
                """
            )
            self._conn.commit()

    def create_team(self, name, budget_tokens, budget_period="monthly",
                    rate_refill=None, rate_burst=None, api_key=None):
        """Create a team. Returns (team row dict, plaintext key)."""
        key = api_key or secrets.token_urlsafe(32)
        now = datetime.now(timezone.utc).isoformat()
        with self._lock:
            cur = self._conn.execute(
                "INSERT INTO teams (name, api_key_hash, budget_tokens, budget_period,"
                " rate_refill, rate_burst, created_at) VALUES (?, ?, ?, ?, ?, ?, ?)",
                (name, hash_key(key), budget_tokens, budget_period,
                 rate_refill, rate_burst, now),
            )
            self._conn.commit()
            team_id = cur.lastrowid
        team = self.get_team_by_id(team_id)
        return team, key

    def seed_demo_teams(self):
        """Create the two demo teams if they do not exist yet."""
        created = []
        for demo in DEMO_TEAMS:
            existing = self.get_team_by_key(demo["key"])
            if existing is None:
                team, _key = self.create_team(
                    demo["name"], demo["budget_tokens"], demo["budget_period"],
                    api_key=demo["key"],
                )
                created.append(team)
        return created

    def get_team_by_key(self, key: str):
        with self._lock:
            row = self._conn.execute(
                "SELECT * FROM teams WHERE api_key_hash = ?", (hash_key(key),)
            ).fetchone()
        return dict(row) if row else None

    def get_team_by_id(self, team_id: int):
        with self._lock:
            row = self._conn.execute(
                "SELECT * FROM teams WHERE id = ?", (team_id,)
            ).fetchone()
        return dict(row) if row else None

    def list_teams(self):
        with self._lock:
            rows = self._conn.execute(
                "SELECT id, name, budget_tokens, budget_period, rate_refill,"
                " rate_burst, created_at FROM teams ORDER BY id"
            ).fetchall()
        return [dict(r) for r in rows]

    def record_usage(self, team_id, model, provider, prompt_tokens,
                     completion_tokens, cost_usd):
        now = datetime.now(timezone.utc).isoformat()
        with self._lock:
            self._conn.execute(
                "INSERT INTO usage (team_id, model, provider, prompt_tokens,"
                " completion_tokens, cost_usd, timestamp) VALUES (?, ?, ?, ?, ?, ?, ?)",
                (team_id, model, provider, prompt_tokens, completion_tokens,
                 cost_usd, now),
            )
            self._conn.commit()

    def get_usage(self, team_id=None, since=None):
        """Usage rows, optionally filtered by team and by start timestamp."""
        query = "SELECT * FROM usage"
        args = []
        clauses = []
        if team_id is not None:
            clauses.append("team_id = ?")
            args.append(team_id)
        if since is not None:
            clauses.append("timestamp >= ?")
            args.append(since)
        if clauses:
            query += " WHERE " + " AND ".join(clauses)
        query += " ORDER BY timestamp DESC"
        with self._lock:
            rows = self._conn.execute(query, args).fetchall()
        return [dict(r) for r in rows]

    def close(self):
        with self._lock:
            self._conn.close()
