"""Supabase storage (Postgres through its REST API), used when SUPABASE_URL is set.

Same methods as store.Store (SQLite), so the pipeline doesn't care which one it writes to.
The secret key bypasses row-level security; the tables have RLS on with no policies, so the
publishable key can't read them.
"""
import base64
import json
import threading
from datetime import datetime, timedelta, timezone

import httpx


class SupabaseError(Exception):
    pass


def key_kind(key: str) -> str:
    """Which kind of Supabase key this is, without revealing it. Only a secret or service_role key can write."""
    key = key.strip()
    if key.startswith("sb_secret_"):
        return "secret"
    if key.startswith("sb_publishable_"):
        return "publishable (read-only, use the secret key)"
    if key.startswith("eyJ"):
        try:
            payload = key.split(".")[1]
            role = json.loads(base64.urlsafe_b64decode(payload + "=" * (-len(payload) % 4))).get("role")
        except (IndexError, ValueError):
            return "unreadable"
        return "service_role (legacy)" if role == "service_role" else f"{role} (legacy, use the secret key)"
    return "missing" if not key else "unrecognised"


def stamp(seconds: float = 0) -> str:
    return (datetime.now(timezone.utc) + timedelta(seconds=seconds)).strftime("%Y-%m-%dT%H:%M:%S.%fZ")


class SupabaseStore:
    def __init__(self, url: str, key: str, client: httpx.Client | None = None):
        key = key.strip()
        self.base = url.rstrip("/") + "/rest/v1"
        self.client = client or httpx.Client(timeout=20)
        self.headers = {"apikey": key, "Content-Type": "application/json"}
        if key.startswith("eyJ"):  # legacy service_role JWT
            self.headers["Authorization"] = f"Bearer {key}"
        self._logs: dict[int, list[str]] = {}
        self.lock = threading.Lock()

    def _req(self, method: str, path: str, *, params=None, json=None, prefer: str | None = None):
        headers = dict(self.headers)
        if prefer:
            headers["Prefer"] = prefer
        r = self.client.request(method, f"{self.base}/{path}", params=params, json=json, headers=headers)
        if r.status_code >= 400:
            try:
                body = r.json()
                why = body.get("message") or body.get("msg") or body.get("hint") or str(body)
            except ValueError:
                why = r.text[:200]
            raise SupabaseError(f"Supabase answered {r.status_code} on {method} {path}: {why}")
        return r.json() if r.content else None

    # runs
    def start_run(self) -> int:
        row = self._req("POST", "runs", json={"status": "running"}, prefer="return=representation")[0]
        self._logs[row["id"]] = []
        return row["id"]

    def log(self, run_id: int, line: str):
        with self.lock:
            lines = self._logs.setdefault(run_id, [])
            lines.append(f"{datetime.now(timezone.utc).strftime('%H:%M:%S')} {line}")
            del lines[:-300]
            self._req("PATCH", "runs", params={"id": f"eq.{run_id}"}, json={"log": lines})

    def finish_run(self, run_id: int, status: str, stats: dict, error: str | None = None):
        self._req("PATCH", "runs", params={"id": f"eq.{run_id}"},
                  json={"status": status, "stats": stats, "error": error, "finished_at": datetime.now(timezone.utc).isoformat()})

    def run(self, run_id: int | None = None) -> dict | None:
        params = {"select": "*", "order": "id.desc", "limit": "1"}
        if run_id:
            params["id"] = f"eq.{run_id}"
        rows = self._req("GET", "runs", params=params)
        if not rows:
            return None
        r = rows[0]
        return {"id": r["id"], "status": r["status"], "startedAt": r["started_at"], "finishedAt": r["finished_at"],
                "log": r["log"] or [], "stats": r["stats"] or {}, "error": r["error"]}

    def run_history(self, limit: int = 50) -> list[dict]:
        rows = self._req("GET", "runs", params={"select": "id,status,started_at,finished_at,error,stats", "order": "id.desc", "limit": str(limit)})
        return [{"id": r["id"], "status": r["status"], "startedAt": r["started_at"], "finishedAt": r.get("finished_at"), "error": r.get("error"), "stats": r["stats"] or {}} for r in rows]

    def mark_stale_runs(self):
        """On Vercel a run lives inside one request (5 minutes at most), so an older 'running' row is dead."""
        cutoff = (datetime.now(timezone.utc) - timedelta(minutes=10)).isoformat()
        self._req("PATCH", "runs", params={"status": "eq.running", "started_at": f"lt.{cutoff}"},
                  json={"status": "failed", "error": "The run was cut off before it finished"})

    def is_running(self) -> bool:
        cutoff = (datetime.now(timezone.utc) - timedelta(minutes=6)).isoformat()
        return bool(self._req("GET", "runs", params={"select": "id", "status": "eq.running", "started_at": f"gt.{cutoff}", "limit": "1"}))

    # companies
    def known(self) -> set[str]:
        """'disqualified' is from when a certificate ended the look at a company: a run scores those again."""
        rows = self._req("GET", "seen", params={"select": "name_key", "or": "(reason.is.null,reason.neq.disqualified)", "limit": "10000"})
        return {r["name_key"] for r in rows}

    def scored(self) -> list[str]:
        """Companies that became leads, newest first."""
        rows = self._req("GET", "seen", params={"select": "name_key", "reason": "in.(qualify,review,drop,disqualified)", "order": "at.desc", "limit": "200"})
        return [r["name_key"] for r in rows]

    def mark_seen(self, key: str, reason: str):
        self._req("POST", "seen", json={"name_key": key, "reason": reason, "at": datetime.now(timezone.utc).isoformat()},
                  prefer="resolution=merge-duplicates")

    def save_lead(self, run_id: int, key: str, lead: dict):
        self._req("POST", "leads", params={"on_conflict": "id"}, json={"id": lead["id"], "name_key": key, "run_id": run_id, "data": lead},
                  prefer="resolution=merge-duplicates")

    def leads(self, limit: int = 200) -> list[dict]:
        rows = self._req("GET", "leads", params={"select": "data", "order": "created_at.desc", "limit": str(limit)})
        return [r["data"] for r in rows]

    def lead(self, lead_id: str) -> dict | None:
        rows = self._req("GET", "leads", params={"select": "data", "id": f"eq.{lead_id}"})
        return rows[0]["data"] if rows else None

    def update_lead(self, lead_id: str, patch: dict):
        self._req("PATCH", "leads", params={"id": f"eq.{lead_id}"}, json={"data": {**(self.lead(lead_id) or {}), **patch}})

    # outreach
    def create_outreach(self, lead_id: str, data: dict, seconds: float) -> bool:
        """Starts a conversation, locked. False when this lead already has one."""
        rows = self._req("POST", "outreach", params={"on_conflict": "lead_id"}, prefer="resolution=ignore-duplicates,return=representation",
                         json={"lead_id": lead_id, "status": data["status"], "data": data, "locked_until": stamp(seconds)})
        return bool(rows)

    def claim_outreach(self, lead_id: str, seconds: float) -> dict | None:
        """Locks a conversation and returns it, or None when someone else holds it or it doesn't exist."""
        rows = self._req("PATCH", "outreach", params={"lead_id": f"eq.{lead_id}", "locked_until": f"lte.{stamp()}", "select": "data"},
                         json={"locked_until": stamp(seconds)}, prefer="return=representation")
        return rows[0]["data"] if rows else None

    def save_outreach(self, lead_id: str, data: dict, release: bool = False):
        body = {"status": data["status"], "data": data, "updated_at": stamp()}
        if release:
            body["locked_until"] = "1970-01-01T00:00:00Z"
        self._req("PATCH", "outreach", params={"lead_id": f"eq.{lead_id}"}, json=body)

    def outreach(self, statuses: list[str] | None = None) -> list[dict]:
        params = {"select": "data", "order": "created_at.desc", "limit": "500"}
        if statuses:
            params["status"] = f"in.({','.join(statuses)})"
        return [r["data"] for r in self._req("GET", "outreach", params=params)]

    def secret(self, name: str) -> str:
        rows = self._req("GET", "app_secrets", params={"select": "value", "name": f"eq.{name}"})
        return rows[0]["value"] if rows else ""

    # reviews
    def save_review(self, lead_id: str, data: dict):
        self._req("POST", "reviews", params={"on_conflict": "lead_id"}, json={"lead_id": lead_id, "at": data["at"], "data": data}, prefer="resolution=merge-duplicates")

    def delete_review(self, lead_id: str):
        self._req("DELETE", "reviews", params={"lead_id": f"eq.{lead_id}"})

    def reviews(self, limit: int = 500) -> list[dict]:
        """Newest first."""
        return [r["data"] for r in self._req("GET", "reviews", params={"select": "data", "order": "at.desc", "limit": str(limit)})]
