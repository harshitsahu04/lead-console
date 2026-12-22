"""SQLite: one row per run and one per lead (the lead is stored as the JSON the dashboard reads)."""
import json
import sqlite3
import threading
import time
from datetime import datetime, timezone
from pathlib import Path

SCHEMA = """
CREATE TABLE IF NOT EXISTS runs (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  status TEXT NOT NULL,           -- running | done | failed
  started_at TEXT, finished_at TEXT,
  log TEXT DEFAULT '[]', stats TEXT DEFAULT '{}', error TEXT
);
CREATE TABLE IF NOT EXISTS leads (
  id TEXT PRIMARY KEY,
  name_key TEXT UNIQUE,
  run_id INTEGER,
  created_at TEXT,
  data TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS seen (
  name_key TEXT PRIMARY KEY,     -- every company the shortlist has looked at, kept or dropped
  reason TEXT, at TEXT
);
CREATE TABLE IF NOT EXISTS outreach (
  lead_id TEXT PRIMARY KEY,      -- one conversation per lead; the agent's state lives in data
  status TEXT NOT NULL,          -- sending | failed | waiting | needs_you | booked | closed
  locked_until REAL DEFAULT 0,   -- one worker per conversation at a time
  updated_at TEXT,
  data TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS reviews (
  lead_id TEXT PRIMARY KEY,      -- the latest decision on this lead's draft
  at TEXT, data TEXT NOT NULL
);
"""


def now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


class Store:
    def __init__(self, path: Path | str):
        path = Path(path)
        if str(path) != ":memory:":
            path.parent.mkdir(parents=True, exist_ok=True)
        self.conn = sqlite3.connect(str(path), check_same_thread=False)
        self.conn.row_factory = sqlite3.Row
        self.lock = threading.Lock()
        with self.lock:
            self.conn.executescript(SCHEMA)
            self.conn.commit()

    def _exec(self, sql: str, args=()):
        with self.lock:
            cur = self.conn.execute(sql, args)
            self.conn.commit()
            return cur

    # runs
    def start_run(self) -> int:
        return self._exec("INSERT INTO runs (status, started_at) VALUES ('running', ?)", (now(),)).lastrowid

    def log(self, run_id: int, line: str):
        with self.lock:
            row = self.conn.execute("SELECT log FROM runs WHERE id=?", (run_id,)).fetchone()
            lines = json.loads(row["log"]) + [f"{datetime.now().strftime('%H:%M:%S')} {line}"]
            self.conn.execute("UPDATE runs SET log=? WHERE id=?", (json.dumps(lines[-300:]), run_id))
            self.conn.commit()

    def finish_run(self, run_id: int, status: str, stats: dict, error: str | None = None):
        self._exec("UPDATE runs SET status=?, finished_at=?, stats=?, error=? WHERE id=?", (status, now(), json.dumps(stats), error, run_id))

    def run(self, run_id: int | None = None) -> dict | None:
        sql = "SELECT * FROM runs WHERE id=?" if run_id else "SELECT * FROM runs ORDER BY id DESC LIMIT 1"
        with self.lock:
            row = self.conn.execute(sql, (run_id,) if run_id else ()).fetchone()
        if not row:
            return None
        return {"id": row["id"], "status": row["status"], "startedAt": row["started_at"], "finishedAt": row["finished_at"],
                "log": json.loads(row["log"]), "stats": json.loads(row["stats"] or "{}"), "error": row["error"]}

    def run_history(self, limit: int = 50) -> list[dict]:
        with self.lock:
            rows = self.conn.execute("SELECT id, status, started_at, finished_at, error, stats FROM runs ORDER BY id DESC LIMIT ?", (limit,)).fetchall()
        return [{"id": r["id"], "status": r["status"], "startedAt": r["started_at"], "finishedAt": r["finished_at"], "error": r["error"], "stats": json.loads(r["stats"] or "{}")} for r in rows]

    def mark_stale_runs(self):
        """A run left 'running' by a stopped server can't finish any more."""
        self._exec("UPDATE runs SET status='failed', error='Server stopped during the run' WHERE status='running'")

    def is_running(self) -> bool:
        with self.lock:
            return self.conn.execute("SELECT 1 FROM runs WHERE status='running' LIMIT 1").fetchone() is not None

    # companies
    def known(self) -> set[str]:
        """'disqualified' is from when a certificate ended the look at a company: a run scores those again."""
        with self.lock:
            return {r[0] for r in self.conn.execute("SELECT name_key FROM seen WHERE reason IS NOT 'disqualified'")}

    def scored(self) -> list[str]:
        """Companies that became leads, newest first."""
        with self.lock:
            return [r[0] for r in self.conn.execute("SELECT name_key FROM seen WHERE reason IN ('qualify','review','drop','disqualified') ORDER BY at DESC LIMIT 200")]

    def mark_seen(self, key: str, reason: str):
        self._exec("INSERT OR REPLACE INTO seen (name_key, reason, at) VALUES (?, ?, ?)", (key, reason, now()))

    def save_lead(self, run_id: int, key: str, lead: dict):
        self._exec("INSERT OR REPLACE INTO leads (id, name_key, run_id, created_at, data) VALUES (?, ?, ?, ?, ?)",
                   (lead["id"], key, run_id, now(), json.dumps(lead)))

    def leads(self, limit: int = 200) -> list[dict]:
        with self.lock:
            rows = self.conn.execute("SELECT data FROM leads ORDER BY created_at DESC LIMIT ?", (limit,)).fetchall()
        return [json.loads(r["data"]) for r in rows]

    def lead(self, lead_id: str) -> dict | None:
        with self.lock:
            row = self.conn.execute("SELECT data FROM leads WHERE id=?", (lead_id,)).fetchone()
        return json.loads(row["data"]) if row else None

    def update_lead(self, lead_id: str, patch: dict):
        self._exec("UPDATE leads SET data=? WHERE id=?", (json.dumps({**(self.lead(lead_id) or {}), **patch}), lead_id))

    # outreach
    def create_outreach(self, lead_id: str, data: dict, seconds: float) -> bool:
        """Starts a conversation, locked. False when this lead already has one."""
        cur = self._exec("INSERT OR IGNORE INTO outreach (lead_id, status, locked_until, updated_at, data) VALUES (?, ?, ?, ?, ?)",
                         (lead_id, data["status"], time.time() + seconds, now(), json.dumps(data)))
        return cur.rowcount == 1

    def claim_outreach(self, lead_id: str, seconds: float) -> dict | None:
        """Locks a conversation and returns it, or None when someone else holds it or it doesn't exist."""
        t = time.time()
        if self._exec("UPDATE outreach SET locked_until=? WHERE lead_id=? AND locked_until<=?", (t + seconds, lead_id, t)).rowcount != 1:
            return None
        with self.lock:
            return json.loads(self.conn.execute("SELECT data FROM outreach WHERE lead_id=?", (lead_id,)).fetchone()["data"])

    def save_outreach(self, lead_id: str, data: dict, release: bool = False):
        self._exec("UPDATE outreach SET status=?, updated_at=?, data=?" + (", locked_until=0" if release else "") + " WHERE lead_id=?",
                   (data["status"], now(), json.dumps(data), lead_id))

    def outreach(self, statuses: list[str] | None = None) -> list[dict]:
        where = f" WHERE status IN ({','.join('?' * len(statuses))})" if statuses else ""
        with self.lock:
            rows = self.conn.execute(f"SELECT data FROM outreach{where} ORDER BY rowid DESC", statuses or []).fetchall()
        return [json.loads(r["data"]) for r in rows]

    def secret(self, name: str) -> str:
        """Only Supabase has a schedule that needs one."""
        return ""

    # reviews
    def save_review(self, lead_id: str, data: dict):
        self._exec("INSERT OR REPLACE INTO reviews (lead_id, at, data) VALUES (?, ?, ?)", (lead_id, data["at"], json.dumps(data)))

    def delete_review(self, lead_id: str):
        self._exec("DELETE FROM reviews WHERE lead_id=?", (lead_id,))

    def reviews(self, limit: int = 500) -> list[dict]:
        """Newest first."""
        with self.lock:
            return [json.loads(r["data"]) for r in self.conn.execute("SELECT data FROM reviews ORDER BY at DESC LIMIT ?", (limit,))]
