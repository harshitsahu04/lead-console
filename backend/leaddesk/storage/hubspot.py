"""HubSpot as the CRM: every lead is a company, its decision-maker a contact, and a booked meeting a deal.

The whole lead is kept on its company (lead_desk_data), so the dashboard reads leads from HubSpot. What HubSpot
isn't built for stays in the bookkeeping store (Supabase or SQLite): run logs, companies already looked at, and the
agent's conversations, which need a lock so two workers never answer the same reply.
"""
import json
from datetime import datetime, timezone
from urllib.parse import quote

import httpx

from .. import rubrics

HOST = "https://api.hubapi.com"
API = f"{HOST}/crm"
VERSION = "2026-09"
ID = "lead_desk_id"
DATA = "lead_desk_data"
FOUND = "lead_desk_found_at"
# HubSpot's own lead statuses. An outcome that isn't listed leaves the status alone.
LEAD_STATUS = {"emailed": "ATTEMPTED_TO_CONTACT", "meeting_booked": "OPEN_DEAL", "not_interested": "UNQUALIFIED"}


class HubSpotError(Exception):
    def __init__(self, message: str, transient: bool = False):
        super().__init__(message)
        self.transient = transient


class HubSpot:
    def __init__(self, key: str, client: httpx.Client | None = None):
        self.client = client or httpx.Client(timeout=20)
        self.headers = {"Authorization": f"Bearer {key}"}

    def _req(self, method: str, path: str, allow: tuple[int, ...] = (), **kw) -> tuple[int, dict]:
        try:
            r = self.client.request(method, f"{HOST}{path}" if path.startswith("/") else f"{API}/{path}", headers=self.headers, **kw)
        except httpx.TransportError as e:
            raise HubSpotError(f"HubSpot didn't answer ({type(e).__name__})", transient=True) from e
        try:
            body = r.json() if r.content else {}
        except ValueError:
            body = {}
        if r.status_code in allow or (r.status_code < 400 and r.status_code != 207):
            return r.status_code, body
        errors = body.get("errors") or [{}]
        why = body.get("message") or errors[0].get("message") or "no reason given"
        if r.status_code == 401:
            raise HubSpotError("HubSpot key was refused: check HUBSPOT_SERVICE_KEY")
        if r.status_code == 403:
            scopes = (errors[0].get("context") or {}).get("requiredGranularScopes") or []
            why = f"the key is missing a permission ({', '.join(scopes) or why})"
        if "does not exist" in why and "lead_desk" in why:
            why += ". Restart the backend to add the lead desk's fields again"
        raise HubSpotError(f"HubSpot answered {r.status_code}: {why}", transient=r.status_code in (423, 429) or r.status_code >= 500)

    def upsert(self, kind: str, id_property: str, value: str, properties: dict[str, str]) -> str:
        """Creates or updates the one record with this unique value, and returns its HubSpot ID."""
        _, body = self._req("POST", f"objects/{VERSION}/{kind}/batch/upsert", json={"inputs": [{"idProperty": id_property, "id": value, "properties": properties}]})
        return body["results"][0]["id"]

    def read(self, kind: str, id_property: str, value: str, properties: list[str]) -> dict | None:
        status, body = self._req("GET", f"objects/{VERSION}/{kind}/{quote(value, safe='')}", allow=(404,), params={"idProperty": id_property, "properties": ",".join(properties)})
        return None if status == 404 else body

    def read_many(self, kind: str, id_property: str, values: list[str], properties: list[str]) -> list[dict]:
        """The records that exist; values without one are left out."""
        out: list[dict] = []
        for i in range(0, len(values), 100):
            inputs = [{"id": v} for v in values[i:i + 100]]
            _, body = self._req("POST", f"objects/{VERSION}/{kind}/batch/read", allow=(207,), json={"idProperty": id_property, "properties": properties, "inputs": inputs})
            out += body.get("results") or []
        return out

    def with_property(self, kind: str, name: str, properties: list[str]) -> list[dict]:
        """Up to 200 records that have this property. HubSpot's search can lag a few seconds behind."""
        query = {"filterGroups": [{"filters": [{"propertyName": name, "operator": "HAS_PROPERTY"}]}], "properties": properties, "limit": 200,
                 "sorts": [{"propertyName": "createdate", "direction": "DESCENDING"}]}
        return self._req("POST", f"objects/{VERSION}/{kind}/search", json=query)[1].get("results") or []

    def link(self, kind: str, record: str, to_kind: str, to_record: str) -> None:
        self._req("PUT", f"objects/{VERSION}/{kind}/{record}/associations/default/{to_kind}/{to_record}")

    def has_property(self, kind: str, name: str) -> bool:
        return self._req("GET", f"properties/{VERSION}/{kind}/{name}", allow=(404,))[0] != 404

    def create_property(self, kind: str, definition: dict) -> bool:
        """False when it's already there."""
        return self._req("POST", f"properties/{VERSION}/{kind}", allow=(409,), json=definition)[0] != 409


def field(name: str, label: str, group: str = "companyinformation", type_: str = "string", look: str = "text", **more) -> dict:
    return {"name": name, "label": label, "groupName": group, "type": type_, "fieldType": look, **more}


COMPANY_FIELDS = [
    field(ID, "Lead desk ID", hasUniqueValue=True),
    field("lead_desk_score", "Lead desk score", type_="number", look="number"),
    field("lead_desk_band", "Lead desk band"),
    field("lead_desk_round", "Lead desk funding round"),
    field("lead_desk_outcome", "Lead desk outcome"),
    field(FOUND, "Lead desk found at", type_="datetime", look="date"),
    field(DATA, "Lead desk data (do not edit)", look="textarea"),
]
DEAL_FIELD = field(ID, "Lead desk ID", "dealinformation", hasUniqueValue=True)


class CrmStore:
    """The store the pipeline and the agent use, with leads in HubSpot and everything else in `local`."""

    def __init__(self, local, hub: HubSpot):
        self.local, self.hub = local, hub

    def __getattr__(self, name: str):  # runs, seen companies and conversations
        return getattr(self.local, name)

    def prepare(self) -> None:
        """First time only: add the lead desk's fields to HubSpot and copy over the leads saved before it."""
        if self.hub.has_property("deals", ID):
            return
        for f in COMPANY_FIELDS:
            self.hub.create_property("companies", f)
        for lead in reversed(self.local.leads()):  # oldest first, so "newest first" still holds
            if self.lead(lead["id"]) is None:
                self.save_lead(0, lead["id"], lead)
        self.hub.create_property("deals", DEAL_FIELD)  # last, because it marks the setup as finished

    def save_lead(self, run_id: int, key: str, lead: dict) -> None:
        score = rubrics.score(lead["signals"])
        company = self.hub.upsert("companies", ID, lead["id"], {
            "name": lead["company"], "domain": lead["domain"], "description": lead["oneLiner"], "lead_desk_score": str(score),
            "lead_desk_band": rubrics.band(score), "lead_desk_round": lead["stage"],
            FOUND: datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.%f")[:-3] + "Z", DATA: json.dumps(lead, ensure_ascii=False)})
        contact = self._contact(lead)
        if contact:
            self.hub.link("contacts", contact, "companies", company)

    def lead(self, lead_id: str) -> dict | None:
        record = self.hub.read("companies", ID, lead_id, [DATA])
        return json.loads(record["properties"][DATA]) if record else None

    def leads(self, limit: int = 200) -> list[dict]:
        wanted = [ID, DATA, FOUND]
        records = {r["properties"][ID]: r for r in self.hub.with_property("companies", ID, wanted)}
        # Search lags behind, so ask for the ones it hasn't listed yet by name.
        unlisted = [k for k in self.local.scored() if k not in records]
        records |= {r["properties"][ID]: r for r in self.hub.read_many("companies", ID, unlisted, wanted)}
        newest = sorted(records.values(), key=lambda r: (r["properties"].get(FOUND) or "", r["id"]), reverse=True)
        return [json.loads(r["properties"][DATA]) for r in newest[:limit] if r["properties"].get(DATA)]

    def update_lead(self, lead_id: str, patch: dict) -> None:
        """Every call here can safely run twice: the agent tries again when HubSpot is busy."""
        lead = self.lead(lead_id)
        if not lead:
            raise HubSpotError(f"HubSpot no longer has a company for {lead_id}")
        lead |= patch
        outcome = patch.get("crm") or {}
        properties = {DATA: json.dumps(lead, ensure_ascii=False)}
        if outcome:
            properties["lead_desk_outcome"] = outcome["outcome"]
        company = self.hub.upsert("companies", ID, lead_id, properties)
        # In test mode the emails went to the test inbox, so this person was never contacted.
        test = outcome.get("test", False)
        status = LEAD_STATUS.get(outcome.get("outcome", ""))
        contact = self._contact(lead, status) if status and not test else None
        if outcome.get("outcome") == "meeting_booked":
            deal = self.hub.upsert("deals", ID, lead_id, {
                "dealname": f"{'[Test] ' if test else ''}{lead['company']}: intro call", "pipeline": "default", "dealstage": "appointmentscheduled",
                "description": f"Intro call booked by the lead desk: {outcome['note']}."})
            self.hub.link("deals", deal, "companies", company)
            if contact:
                self.hub.link("deals", deal, "contacts", contact)

    def _contact(self, lead: dict, status: str | None = None) -> str | None:
        c = lead.get("contact") or {}
        if not c.get("email"):
            return None
        first, _, last = c["name"].partition(" ")
        properties = {"firstname": first, "lastname": last, "jobtitle": c["title"], "company": lead["company"]}
        if status:
            properties["hs_lead_status"] = status
        return self.hub.upsert("contacts", "email", c["email"], properties)
