"""Stand-ins for Resend, the language model and HubSpot, so everything runs with no keys or network."""
import base64
import json
from collections import defaultdict
from datetime import datetime, timedelta, timezone
from email.utils import format_datetime, parseaddr
from zoneinfo import ZoneInfo

import httpx

from leaddesk.llm import LLMError

DOMAIN = "desk.resend.example"
NOW = datetime(2026, 12, 21, 5, 30, tzinfo=timezone.utc)  # Monday 21 Dec 2026, 11:00 am in India


class FakeResend:
    """Answers the same HTTP calls Resend does. `faults[name]` holds what to do to the next calls:
    a Response, "timeout" (nothing happened) or "late" (it happened, but the answer never came)."""

    def __init__(self, clock):
        self.clock = clock
        self.out: list[dict] = []  # sent, as Resend got them, plus id
        self.inbox: list[dict] = []
        self.keys: dict[str, tuple] = {}
        self.events: dict[str, str] = {}
        self.webhooks: list[dict] = []
        self.faults: dict[str, list] = defaultdict(list)
        self.calls: dict[str, int] = defaultdict(int)
        self.client = httpx.Client(transport=httpx.MockTransport(self.handle))

    # what tests use
    def sent(self) -> list[dict]:
        return self.out

    def invites(self) -> list[str]:
        """The calendar files that went out."""
        return [base64.b64decode(a["content"]).decode() for m in self.out for a in m.get("attachments") or []]

    def reply(self, text: str, sender: str, zone: int | None = 330, to: str = "", html: str | None = None, attachments=(), dmarc="pass", **headers) -> str:
        """Someone writes to the conversation's address."""
        date = self.clock().astimezone(timezone(timedelta(minutes=zone)) if zone is not None else timezone.utc)
        mid = f"in{len(self.inbox) + 1}"
        self.inbox.append({
            "id": mid, "to": [to or self.out[0]["reply_to"]], "from": sender, "created_at": self.clock().isoformat(), "subject": "Re: hello",
            "message_id": f"<{mid}@mail>", "text": text if html is None else None, "html": html, "attachments": list(attachments), "authentication": {"dmarc": dmarc},
            "headers": {"from": f"Someone <{sender}>", "date": format_datetime(date), **{k.lower(): v for k, v in headers.items()}}})
        return mid

    # the HTTP side
    def handle(self, req: httpx.Request) -> httpx.Response:
        assert req.url.host == "api.resend.com" and req.headers["authorization"] == "Bearer re_test"
        path = req.url.path
        if req.method == "POST" and path == "/emails":
            return self._do("send", lambda: self._send(req.headers["idempotency-key"], json.loads(req.content)))
        if path == "/emails/receiving":
            to = req.url.params["to"]
            listed = [{k: v for k, v in m.items() if k not in ("text", "html", "headers", "authentication")} for m in reversed(self.inbox) if to in m["to"]]
            return self._do("list", lambda: {"object": "list", "has_more": False, "data": listed})
        if path.startswith("/emails/receiving/"):
            return self._do("read", lambda: next(m for m in self.inbox if m["id"] == path.rsplit("/", 1)[1]))
        if path.startswith("/emails/"):
            return self._do("status", lambda: {"id": path[8:], "last_event": self.events.get(path[8:], "delivered")})
        if path == "/webhooks" and req.method == "GET":
            return self._do("webhooks", lambda: {"data": self.webhooks})
        if path == "/webhooks":
            return self._do("add_webhook", lambda: self.webhooks.append({"status": "enabled", **json.loads(req.content)}) or {"id": "wh1"})
        return httpx.Response(404, json={"name": "not_found", "message": "no such route"})

    def _do(self, name, action) -> httpx.Response:
        self.calls[name] += 1
        fault = self.faults[name].pop(0) if self.faults[name] else None
        if fault == "timeout":
            raise httpx.ReadTimeout("timed out")
        if isinstance(fault, httpx.Response):
            return fault
        done = action()
        if fault == "late":
            raise httpx.ReadTimeout("timed out")
        return done if isinstance(done, httpx.Response) else httpx.Response(200, json=done)

    def _send(self, key: str, body: dict):
        if key in self.keys:
            old, mid = self.keys[key]
            return {"id": mid} if old == body else httpx.Response(409, json={"name": "invalid_idempotent_request", "message": "Same key, different payload"})
        assert isinstance(body["to"], str) and parseaddr(body["from"])[1]
        mid = f"out{len(self.out) + 1}"
        self.keys[key] = (body, mid)
        self.out.append({**body, "id": mid})
        return {"id": mid}


RESTRICTED = httpx.Response(401, json={"name": "restricted_api_key", "message": "This API key is restricted to only send emails."})


class ScriptedModel:
    """Plays back tool choices. Each item is (tool, input), a function of the last tool result, text, or an exception."""

    def __init__(self, *script):
        self.script = list(script)
        self.seen: list[list] = []

    def json(self, *_, **__):
        raise LLMError("this stand-in only plays tool choices")

    def turn(self, system, tools, messages):
        self.seen.append(messages)
        item = self.script.pop(0)
        if callable(item):
            item = item(json.loads(messages[-1]["content"]))
        if isinstance(item, Exception):
            raise item
        if isinstance(item, str):
            return {"role": "assistant", "content": item}
        name, args = item
        arguments = args if isinstance(args, str) else json.dumps(args)
        return {"role": "assistant", "content": "", "tool_calls": [{"id": f"c{len(self.seen)}", "type": "function", "function": {"name": name, "arguments": arguments}}]}


class FakeHubSpot:
    """Answers the CRM calls HubSpot's 2026-09 API does. Like the real one, it refuses properties nobody created
    and its search lags behind: new records show up there only after `index()`."""

    BUILT_IN = {"companies": {"name", "domain", "description"}, "contacts": {"email", "firstname", "lastname", "jobtitle", "company", "hs_lead_status"},
                "deals": {"dealname", "pipeline", "dealstage", "description"}}

    def __init__(self):
        self.records: dict[str, dict[str, dict]] = {"companies": {}, "contacts": {}, "deals": {}}
        self.properties = {k: {p: False for p in v} for k, v in self.BUILT_IN.items()}
        self.properties["contacts"]["email"] = True
        self.links: set[tuple] = set()
        self.indexed: set[str] = set()
        self.faults: list = []
        self.calls: list[str] = []
        self.client = httpx.Client(transport=httpx.MockTransport(self.handle))

    def index(self):
        self.indexed = set(self.records["companies"])

    def all(self, kind: str) -> list[dict]:
        return list(self.records[kind].values())

    def handle(self, req: httpx.Request) -> httpx.Response:
        assert req.url.host == "api.hubapi.com" and req.headers["authorization"] == "Bearer pat-test"
        self.calls.append(f"{req.method} {req.url.path}")
        if self.faults:
            fault = self.faults.pop(0)
            if isinstance(fault, Exception):
                raise fault
            return fault
        parts = req.url.path.strip("/").split("/")
        body = json.loads(req.content) if req.content else {}
        assert parts[:1] == ["crm"] and parts[2] == "2026-09"
        kind = parts[3]
        if parts[1] == "properties":
            if req.method == "GET":
                return httpx.Response(200, json={"name": parts[4]}) if parts[4] in self.properties[kind] else self.no(404, "no such property")
            if body["name"] in self.properties[kind]:
                return self.no(409, f"A property named '{body['name']}' already exists.")
            self.properties[kind][body["name"]] = body.get("hasUniqueValue", False)
            return httpx.Response(201, json=body)
        if parts[4:] == ["batch", "upsert"]:
            (one,) = body["inputs"]
            unknown = set(one["properties"]) - set(self.properties[kind])
            if unknown or not self.properties[kind].get(one["idProperty"]):
                return self.no(400, f"Property \"{next(iter(unknown), one['idProperty'])}\" does not exist")
            assert all(isinstance(v, str) and len(v) <= 65_536 for v in one["properties"].values())
            found = self.find(kind, one["idProperty"], one["id"])
            rid = found or f"{kind}-{len(self.records[kind]) + 1}"
            self.records[kind].setdefault(rid, {}).update({**one["properties"], one["idProperty"]: one["id"]})
            return httpx.Response(200, json={"status": "COMPLETE", "results": [{"id": rid, "new": not found, "properties": self.records[kind][rid]}]})
        if parts[4:] == ["batch", "read"]:
            assert len(body["inputs"]) <= 100
            ids = [self.find(kind, body["idProperty"], i["id"]) for i in body["inputs"]]
            missing = ids.count(None)
            return httpx.Response(207 if missing else 200, json={"results": [self.show(kind, i, body["properties"]) for i in ids if i], "numErrors": missing,
                                                                 "errors": [{"message": "not found", "category": "OBJECT_NOT_FOUND"}] * bool(missing)})
        if parts[4:] == ["search"]:
            (f,) = body["filterGroups"][0]["filters"]
            assert f["operator"] == "HAS_PROPERTY"
            return httpx.Response(200, json={"results": [self.show(kind, i, body["properties"]) for i, r in self.records[kind].items() if i in self.indexed and f["propertyName"] in r]})
        if req.method == "PUT" and parts[5:7] == ["associations", "default"]:
            self.links.add((kind, parts[4], parts[7], parts[8]))
            return httpx.Response(200, json={})
        if req.method == "GET":
            rid = self.find(kind, req.url.params["idProperty"], parts[4])
            return httpx.Response(200, json=self.show(kind, rid, req.url.params["properties"].split(","))) if rid else self.no(404, "resource not found")
        return self.no(404, "no such route")

    def find(self, kind, prop, value):
        return next((i for i, r in self.records[kind].items() if r.get(prop) == value), None)

    def show(self, kind, rid, props):
        return {"id": rid, "properties": {p: self.records[kind][rid].get(p) for p in props}}

    @staticmethod
    def no(status, message):
        return httpx.Response(status, json={"status": "error", "message": message, "category": "VALIDATION_ERROR"})


class FakeScheduler:
    """HubSpot's meetings tool: one scheduling page on one connected calendar. Times are given as ISO text.
    `faults[name]` works as in FakeResend, for "links", "times" and "book"."""

    ALL_DAY = [f"{h:02d}:{m:02d}" for h in range(10, 18) for m in (0, 15, 30, 45)]

    def __init__(self, clock):
        self.clock = clock
        self.links = [{"id": "1", "slug": "harshit", "name": "Calls", "type": "PERSONAL_LINK", "defaultLink": True, "link": "https://meetings.example/harshit"}]
        self.lengths = [15, 30]  # minutes the page offers
        self.taken: set[int] = set()
        self.connected = True
        self.answer: dict = {}  # what to change in the booking's answer
        self.booked: list[dict] = []
        self.faults: dict[str, list] = defaultdict(list)
        self.calls: list[str] = []
        self.client = httpx.Client(transport=httpx.MockTransport(self.handle))

    def take(self, start: str):
        self.taken.add(self.ms(start))

    @staticmethod
    def ms(start: str) -> int:
        return int(datetime.fromisoformat(start).timestamp() * 1000)

    def handle(self, req: httpx.Request) -> httpx.Response:
        assert req.url.host == "api.hubapi.com" and req.headers["authorization"] == "Bearer pat-test"
        base, path = "/scheduler/2026-09/meetings/meeting-links", req.url.raw_path.decode().split("?")[0]
        assert path.startswith(base)
        if path == base:
            return self._do("links", lambda: {"total": len(self.links), "results": self.links})
        if path.startswith(f"{base}/book/availability-page/"):
            assert path.rsplit("/", 1)[1] in {x["slug"].replace("/", "%2F") for x in self.links}
            return self._do("times", lambda: self._times(req.url.params["timezone"], int(req.url.params["monthOffset"])))
        assert (req.method, path) == ("POST", f"{base}/book")
        return self._do("book", lambda: self._book(json.loads(req.content)))



    def _do(self, name, action) -> httpx.Response:
        self.calls.append(name)
        fault = self.faults[name].pop(0) if self.faults[name] else None
        if fault == "timeout":
            raise httpx.ReadTimeout("timed out")
        if isinstance(fault, httpx.Response):
            return fault
        done = action()
        if fault == "late":
            raise httpx.ReadTimeout("timed out")
        return done if isinstance(done, httpx.Response) else httpx.Response(200, json=done)

    def _open(self, zone: str, offset: int) -> list[int]:
        """The open starts in one calendar month, as the page works them out."""
        here = self.clock().astimezone(ZoneInfo(zone))
        month = here.year * 12 + here.month - 1 + offset
        day, out = datetime(month // 12, month % 12 + 1, 1, tzinfo=ZoneInfo(zone)), []
        while day.month == month % 12 + 1:
            if day.weekday() < 5:
                out += [int(day.replace(hour=int(t[:2]), minute=int(t[3:])).timestamp() * 1000) for t in self.ALL_DAY]
            day += timedelta(days=1)
        return [t for t in out if t > self.clock().timestamp() * 1000 and t not in self.taken]

    def _times(self, zone: str, offset: int) -> dict:
        by_length = {str(n * 60_000): {"meetingDurationMillis": n * 60_000, "availabilities": [
            {"startMillisUtc": t, "endMillisUtc": t + n * 60_000} for t in self._open(zone, offset)]} for n in self.lengths}
        return {"allUsersBusyTimes": [{"isOffline": not self.connected, "busyTimes": [], "meetingsUser": {"id": "7", "userId": "70"}}],
                "linkAvailability": {"hasMore": True, "linkAvailabilityByDuration": by_length}}

    def _book(self, body: dict):
        assert {"slug", "firstName", "lastName", "email", "startTime", "duration", "formFields", "legalConsentResponses", "likelyAvailableUserIds"} <= set(body)
        if body["startTime"] in self.taken:
            return httpx.Response(400, json={"status": "error", "message": "The requested time is no longer available", "category": "VALIDATION_ERROR"})
        self.taken.add(body["startTime"])
        self.booked.append(body)
        iso = lambda t: datetime.fromtimestamp(t / 1000, timezone.utc).isoformat().replace("+00:00", "Z")  # noqa: E731
        return {"calendarEventId": "ev1" if self.connected else "", "isOffline": not self.connected, "start": iso(body["startTime"]),
                "end": iso(body["startTime"] + body["duration"]), "duration": body["duration"], "contactId": "c1", "subject": "Call",
                "webConferenceUrl": "https://meet.google.com/abc-defg-hij", **self.answer}
