"""Email through Resend: sends the approved emails and the agent's answers, and reads the replies.

Every conversation has its own reply address, so a reply always finds its way back to the right one. Every send
carries a key that Resend remembers for 24 hours: sending again with the same key never emails anyone twice.
"""
import base64
import re
from collections.abc import Callable, Iterator, Set
from contextlib import contextmanager
from datetime import datetime, timezone
from email.utils import parseaddr, parsedate_to_datetime

import httpx

from ..scraper.scraper import parse_html

API = "https://api.resend.com"

# Anyone can have an address there, so sharing one says nothing.
PUBLIC_MAIL = {"gmail.com", "googlemail.com", "outlook.com", "hotmail.com", "live.com", "yahoo.com", "yahoo.co.in", "icloud.com", "me.com", "proton.me", "protonmail.com",
               "aol.com", "zoho.com", "zohomail.in", "rediffmail.com", "gmx.com", "mail.com", "yandex.com"}


class MailError(Exception):
    def __init__(self, message: str, transient: bool = False, setup: bool = False):
        super().__init__(message)
        self.transient = transient
        self.setup = setup  # nothing will work until someone fixes the account or the key


def what_looks_wrong(key: str) -> str:
    """A hint about a refused key that doesn't give the key away."""
    if not key.startswith("re_"):
        kind = "looks like an ID, not a key" if re.fullmatch(r"[0-9a-f]{8}(-[0-9a-f]{4}){3}-[0-9a-f]{12}", key, re.I) else "isn't a Resend key"
        return f"The saved value has {len(key)} characters and doesn't start with re_, so it {kind}"
    if len(key) < 30:
        return f"It has only {len(key)} characters, so it looks cut off: Resend shows the whole key just once, when it's created"
    return "It looks complete, so it may have been deleted or belong to another account"


def utc(dt: datetime) -> str:
    return dt.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def new_text(text: str) -> str:
    """What this person just wrote, without the quoted thread under it."""
    lines = [line for line in text.replace("\r\n", "\n").split("\n") if not line.startswith(">")]
    quoted = r"\n\s*On [^\n]{5,200}(?:\n[^\n]{0,200})?wrote:\s*(?:\n|$)|\n-{2,}\s*Original Message\s*-{2,}|\n_{10,}\n"
    out = re.split(quoted, "\n" + "\n".join(lines))[0]
    return re.sub(r"\n{3,}", "\n\n", out).strip()


def from_html(html: str) -> str:
    html = re.split(r"<div[^>]+class=[\"'][^\"']*gmail_quote", html, maxsplit=1, flags=re.I)[0]
    return parse_html(re.sub(r"(?is)<blockquote\b.*?</blockquote>", " ", html), "")["markdown"]


def read_message(m: dict) -> dict:
    h = {k.lower(): str(v) for k, v in (m.get("headers") or {}).items()}
    name, address = parseaddr(h.get("from") or m["from"])
    zone = ""
    try:
        zone = parsedate_to_datetime(h.get("date", "")).strftime("%z")
    except (TypeError, ValueError):
        pass
    is_answer = any((a.get("content_type") or "").startswith("text/calendar") for a in m.get("attachments") or [])
    answer = re.match(r"(accepted|declined|tentative)", h.get("subject") or m.get("subject") or "", re.I)
    return {
        "id": m["id"],
        "from": (address or m["from"]).lower(),
        "name": name,
        "at": utc(datetime.fromisoformat(m["created_at"])),
        # The writer's own offset, from their mail app. Servers often stamp +0000, which tells us nothing.
        "zone": f"{zone[:3]}:{zone[3:5]}" if zone and zone not in ("+0000", "-0000") else "",
        "messageId": m.get("message_id") or "",
        "auto": h.get("auto-submitted", "no").lower() != "no" or "x-autoreply" in h,
        "forged": (m.get("authentication") or {}).get("dmarc") == "fail",
        "answer": answer.group(1).lower() if is_answer and answer else "",  # their calendar app answering the invite
        "text": new_text(m.get("text") or from_html(m.get("html") or ""))[:6000],
    }


class Resend:
    def __init__(self, key: str, sender: str, client: httpx.Client | None = None, send_key: str = "", reply_domain: str = ""):
        self.client = client or httpx.Client(timeout=20)
        self.key, self.send_key, self.sender, self.reply_domain = key, send_key or key, sender, reply_domain

    def address_for(self, conversation: str) -> str:
        return f"{conversation}@{self.reply_domain}"

    def _req(self, method: str, path: str, headers: dict | None = None, **kw) -> dict:
        key = self.send_key if (method, path) == ("POST", "/emails") else self.key
        try:
            r = self.client.request(method, f"{API}{path}", headers={"Authorization": f"Bearer {key}", **(headers or {})}, **kw)
        except httpx.TransportError as e:
            raise MailError(f"Resend didn't answer ({type(e).__name__})", transient=True) from e
        if r.status_code < 400:
            return r.json()
        try:
            body = r.json()
        except ValueError:
            body = {}
        name, why = body.get("name", ""), body.get("message") or "no reason given"
        if name == "restricted_api_key" and "only send" in why:
            raise MailError("The Resend key can only send, so replies can't be read. Create a key with Full access and set it as RESEND_FULL_ACCESS_API", setup=True)
        if r.status_code == 401 or "API key is invalid" in why:
            raise MailError(f"Resend refused the key. {what_looks_wrong(key)}. Check RESEND_FULL_ACCESS_API (reads replies) and RESEND_API_KEY (sends)", setup=True)
        if "only send testing emails" in why:
            raise MailError("Resend only lets this account email its own address until you verify a domain at resend.com/domains")
        passing = (r.status_code == 429 and "quota" not in name) or r.status_code >= 500 or name == "concurrent_idempotent_requests"
        raise MailError(f"Resend answered {r.status_code}: {why}", transient=passing)

    def send(self, to: str, subject: str, text: str, key: str, reply_to: str, in_reply_to: str = "", invite: str = "") -> str:
        body: dict = {"from": self.sender, "to": to, "subject": subject, "text": text, "reply_to": reply_to}
        if in_reply_to:
            body["headers"] = {"In-Reply-To": in_reply_to, "References": in_reply_to}
        if invite:
            body["attachments"] = [{"filename": "invite.ics", "content": base64.b64encode(invite.encode()).decode(), "content_type": "text/calendar; charset=utf-8; method=REQUEST"}]
        return self._req("POST", "/emails", headers={"Idempotency-Key": key}, json=body)["id"]

    def received(self, address: str, skip: Set[str], wrote_to: str = "") -> list[dict]:
        """Mail to one conversation's address that isn't in `skip`, oldest first. `wrote_to` is only for Gmail."""
        listed = self._req("GET", "/emails/receiving", params={"to": address, "limit": "100"})["data"]
        fresh = [m["id"] for m in reversed(listed) if m["id"] not in skip]
        return [read_message(self._req("GET", f"/emails/receiving/{i}")) for i in fresh]

    def status(self, email_id: str) -> str:
        """What last happened to an email we sent: delivered, bounced, complained …"""
        return self._req("GET", f"/emails/{email_id}").get("last_event") or ""

    @contextmanager
    def listen(self) -> Iterator[Callable[[], set[str]]]:
        """Nothing to listen to: Resend calls us (watch)."""
        yield set

    def watch(self, url: str) -> None:
        """Have Resend call this address whenever a reply arrives."""
        if not any(w.get("endpoint") == url for w in self._req("GET", "/webhooks").get("data") or []):
            self._req("POST", "/webhooks", json={"endpoint": url, "events": ["email.received"]})
