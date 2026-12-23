"""Conversations with prospects: send the approved email, check for replies, hand over, close.

A person starts every conversation (send), or in test mode a finished run does (dispatch). After that `check` reads each open one and runs the agent on
whatever is new. A record looks like this:

    leadId, company, contact, title      who
    to, test                             where the emails go; fixed when the first one is sent
    replyTo                              this conversation's own address, where the answers arrive
    subject, approvedAt
    status                               sending | failed | waiting | needs_you | booked | closed
    needs                                why a person is needed
    state                                Session 4's six fields (agent.EMPTY_STATE)
    messages                             [{from: us | them | step, text, at, id?}]
    known, offered, pending, faults,     bookkeeping: messages dealt with, times ever offered, an email being
    lastSent, lastMessageId              sent, failed attempts in a row, and what the next email answers
    delivery                             bounced | complained | suppressed | failed, once we hear it didn't arrive
    run, answers                         the run that sent it by itself, if one did; how many questions the agent has answered
    meeting                              {start, end, label, meet} once booked
    booking                              the time being booked in HubSpot; empty once we know how it went
"""
import hashlib
import logging
import re
import secrets
import time
from datetime import datetime, timedelta

from .. import rubrics
from ..drafts.draft import name_company
from ..drafts.reviews import label, review
from ..llm import LLMError
from ..mail.mail import MailError, utc
from .agent import EMPTY_STATE, Deps, HandOver, ReplyRun, deliver, log_outcome
from .reading import read_reply

LOCK = 280  # seconds; longer than one reply takes, shorter than Vercel's 300-second limit
KEY_LIFE = timedelta(hours=23)  # Resend remembers a send key for 24 hours
READINGS = 4  # replies labelled per check: each takes a call to both models, and the free limit is 10 a minute
READ_AGAIN = [timedelta(minutes=m) for m in (1, 5, 20, 60)]  # after each failed try; then it stays unread
EMAIL = re.compile(r"[^@\s,;<>\"]+@[^@\s,;<>\"]+\.[^@\s,;<>\"]+")
UNDELIVERED = {"bounced": "The email bounced. Check the address.", "complained": "They marked the email as spam. Don't write to them again.",
               "suppressed": "Resend didn't deliver the email: this address bounced or complained before.", "failed": "Resend couldn't deliver the email."}


def replies_to_read(rec: dict, now: datetime, both: bool) -> list[dict]:
    """What a person wrote, that the agent is done with and that isn't labelled yet, by `both` models if there are two."""
    out = []
    for m, after in zip(rec["messages"], [*rec["messages"][1:], {}], strict=True):
        r = m.get("reading") or {}
        done = r.get("label") and (r.get("second") or not both)
        if (m["from"] == "them" and m.get("id") in rec["known"] and not done and not after.get("text", "").startswith("Automatic reply")
                and r.get("tries", 0) <= len(READ_AGAIN) and (not r or now - datetime.fromisoformat(r["at"]) > READ_AGAIN[r["tries"] - 1])):
            out.append(m)
    return out


def suppressed(store, lead: dict) -> bool:
    """Whether this person or company has told us no. A no covers the company's other leads too, such as one found under a second name."""
    ours = {(lead.get("contact") or {}).get("email", "").lower(), lead.get("domain") or lead["id"]} - {""}
    for r in store.outreach():
        if r["state"]["reply_status"] == "not_interested" and (other := store.lead(r["leadId"])):
            if ours & {(other.get("contact") or {}).get("email", "").lower(), other.get("domain") or other["id"]}:
                return True
    return False


class NotAllowed(Exception):
    """The request can't be done as asked; the message says why."""


def same_inbox(a: str, b: str) -> bool:
    """me+test@gmail.com and me@gmail.com are the same inbox."""
    strip = lambda x: re.sub(r"\+[^@]*@", "@", x.lower())  # noqa: E731
    return strip(a) == strip(b)


# Anyone can have an address there, so sharing one says nothing.
PUBLIC_MAIL = {"gmail.com", "googlemail.com", "outlook.com", "hotmail.com", "live.com", "yahoo.com", "yahoo.co.in", "icloud.com", "me.com", "proton.me", "protonmail.com",
               "aol.com", "zoho.com", "zohomail.in", "rediffmail.com", "gmx.com", "mail.com", "yandex.com"}


def colleagues(a: str, b: str) -> bool:
    ours, theirs = (x.lower().rpartition("@")[2] for x in (a, b))
    return ours == theirs and ours not in PUBLIC_MAIL


class Desk:
    def __init__(self, deps: Deps):
        self.d = deps
        self.watching = False

    # 1. A person approves and sends
    def send(self, lead_id: str, subject: str, body: str, why: str = "", run: int | None = None) -> dict:
        """`run` is the pipeline run that sends this by itself, when no person did."""
        d, now = self.d, self.d.now()
        lead = d.store.lead(lead_id)
        if not lead or not (lead.get("contact") or {}).get("email"):
            raise NotAllowed("This lead has no email address.")
        if suppressed(d.store, lead):
            raise NotAllowed("They told us no, so we don't write to this company again.")
        subject, body = " ".join(subject.split()), body.strip()
        if not subject or not body:
            raise NotAllowed("The email needs a subject and a body.")
        if run is not None or body == ((lead.get("draft") or {}).get("body") or "").strip():
            said = name_company(body, lead["company"])  # drafts from before they always named it
        else:
            said = body  # someone's own words go out as typed
        to = d.settings.test_inbox if d.settings.test_mode else lead["contact"]["email"]
        if not EMAIL.fullmatch(to):
            raise NotAllowed("OUTREACH_TEST_INBOX isn't an email address." if d.settings.test_mode else f"'{to}' isn't an email address.")
        rec = {
            "leadId": lead_id, "company": lead["company"], "contact": lead["contact"]["name"], "title": lead["contact"]["title"], "foundBy": lead["contact"].get("foundBy", ""),
            "to": to, "test": d.settings.test_mode, "replyTo": d.mail.address_for(f"{lead_id[:30]}-{secrets.token_hex(4)}".lower()), "subject": subject,
            "approvedAt": utc(now), "status": "sending", "needs": "", "state": dict(EMPTY_STATE), "messages": [], "known": [], "offered": [], "pending": None,
            "faults": 0, "lastSent": "", "lastMessageId": "", "meeting": None,
        }
        if run is not None:
            rec["run"] = run
        if not d.store.create_outreach(lead_id, rec, LOCK):
            old = d.store.claim_outreach(lead_id, LOCK)
            if not old:
                raise NotAllowed("This email is being sent right now.")
            if old["status"] not in ("failed", "sending"):
                d.store.save_outreach(lead_id, old, release=True)
                raise NotAllowed("This email was already sent.")
            rec["replyTo"] = old["replyTo"]  # same email, same key: Resend won't send a second copy
        # Checked after the conversation is saved: a rejection arriving now sees it, and one that came before is seen here.
        if any(r["id"] == lead_id and r["action"] == "rejected" for r in d.store.reviews()):
            d.store.save_outreach(lead_id, rec | {"status": "failed", "needs": "The draft was rejected."}, release=True)
            raise NotAllowed("This draft was rejected. Undo that first.")
        try:
            rec["lastSent"] = self._first_email(rec, said)
        except MailError as e:
            rec |= {"status": "failed", "needs": f"{e}."}
            d.store.save_outreach(lead_id, rec, release=True)
            raise
        rec |= {"status": "waiting", "messages": [{"from": "us", "text": said, "at": utc(d.now())}]}
        d.store.save_outreach(lead_id, rec, release=True)
        if run is None:
            self._learn(lead, body, why)
        self._watch()
        try:
            log_outcome(d, rec, "emailed", subject)
        except HandOver:
            pass  # the email is out; the next outcome updates the CRM
        return rec

    def dispatch(self, run_id: int) -> dict:
        """In test mode, send the best waiting drafts once a run is over: this run's own first, then by score.
        Asking again for the same run carries on where it stopped and never sends more than the target."""
        d, st = self.d, self.d.settings
        out: dict = {"target": st.auto_send if st.test_mode else 0, "sent": 0, "errors": []}
        if not out["target"]:
            return out
        ready = [x for x in d.store.leads() if (x.get("contact") or {}).get("email") and (x.get("draft") or {}).get("body")
                 and rubrics.band_of(x, st.accept_certified) == "qualify"]
        ready.sort(key=lambda x: (x.get("runId") != run_id, -rubrics.score(x["signals"])))
        tried: set[str] = set()
        while True:
            talks = d.store.outreach()
            out["sent"] = sum(r.get("run") == run_id and r["status"] != "failed" for r in talks)
            if out["sent"] >= out["target"] or len(tried) >= 3 * out["target"]:
                return out
            taken = tried | {r["leadId"] for r in talks if r["status"] != "failed"} | {r["id"] for r in d.store.reviews() if r["action"] == "rejected"}
            lead = next((x for x in ready if x["id"] not in taken), None)
            if not lead:
                return out
            tried.add(lead["id"])
            try:
                self.send(lead["id"], lead["draft"]["subject"], lead["draft"]["body"], run=run_id)
            except (MailError, NotAllowed) as e:
                if getattr(e, "setup", False):
                    raise  # the same for every draft
                out["errors"].append(f"{lead['company']}: {e}")

    def _learn(self, lead: dict, body: str, why: str) -> None:
        d = self.d
        made = review(lead, body, why, utc(d.now()))
        d.store.save_review(lead["id"], made)
        try:
            if changes := label(made, d.model):
                d.store.save_review(lead["id"], made | {"changes": changes})
        except Exception:  # the email is out and the review is kept, so whatever this is, it mustn't look like a failed send
            logging.getLogger("uvicorn.error").exception("Labelling an edit failed")

    def _first_email(self, rec: dict, body: str) -> str:
        """Retry table, send_email: one more try after a fault that may pass."""
        parts = "|".join((rec["to"], rec["replyTo"], rec["subject"], body))
        key = f"first-{rec['leadId']}-{hashlib.sha256(parts.encode()).hexdigest()[:32]}"
        for last in (False, True):
            try:
                return self.d.mail.send(rec["to"], rec["subject"], body, key, rec["replyTo"])
            except MailError as e:
                if last or not e.transient:
                    raise
                self.d.sleep(2)
        raise AssertionError("unreachable")

    def _watch(self) -> None:
        """Ask Resend to tell us about replies. Without it, they're still found by the regular check."""
        url = self.d.settings.webhook_url
        if url and not self.watching:
            try:
                self.d.mail.watch(url)
                self.watching = True
            except MailError:
                pass

    # 2. The agent takes the replies
    def check(self, budget: float = 200, only: set[str] | None = None) -> dict:
        """Every open conversation, or `only` these leads'."""
        started, out = time.monotonic(), {"checked": 0, "changed": 0, "errors": []}
        self._watch()
        for item in self.d.store.outreach(["waiting", "booked"]):
            if only is not None and item["leadId"] not in only:
                continue
            if item["status"] == "booked" and datetime.fromisoformat(item["meeting"]["end"]) < self.d.now():
                continue
            if time.monotonic() - started > budget:
                break  # the rest wait for the next check
            rec = self.d.store.claim_outreach(item["leadId"], LOCK)
            if not rec:
                continue
            before = (rec["status"], len(rec["messages"]))
            try:
                if rec["status"] in ("waiting", "booked"):
                    self._read(rec)
                rec["faults"] = 0
            except (MailError, LLMError) as e:
                if getattr(e, "setup", False):
                    out["errors"].append(f"{e}.")  # the same for every conversation, and not their fault
                    break
                # Nothing was marked as read, so the next check tries again. After three in a row, ask a person.
                out["errors"].append(f"{rec['company']}: {e}")
                rec["faults"] += 1
                if rec["faults"] >= 3 and (rec["status"] == "waiting" or isinstance(e, LLMError)):
                    rec |= {"status": "needs_you", "needs": f"The agent failed three times in a row: {e}", "faults": 0}
            finally:
                self.d.store.save_outreach(rec["leadId"], rec, release=True)
            out["checked"] += 1
            out["changed"] += before != (rec["status"], len(rec["messages"]))
        try:
            self._understand(budget - (time.monotonic() - started), only)
        except Exception:  # only a label is missing; the replies themselves are dealt with
            logging.getLogger("uvicorn.error").exception("Reading the replies failed")
        return out

    def _understand(self, budget: float, only: set[str] | None) -> None:
        """Label the replies the agent has dealt with, for the Live results page. Closed conversations too: a no is a reply."""
        d, started, left = self.d, time.monotonic(), READINGS
        for item in d.store.outreach():
            if only is not None and item["leadId"] not in only:
                continue
            for m in replies_to_read(item, d.now(), d.second is not None):
                if not left or time.monotonic() - started > budget:
                    return
                left -= 1
                # Marked before the models are asked, so that two dashboards don't both pay for it. The conversation isn't
                # kept locked meanwhile: a person may want to answer.
                was = (m.get("reading") or {}).get("tries", 0)
                first = {k: m["reading"][k] for k in ("label", "reason", "words")} if (m.get("reading") or {}).get("label") else None
                tried = {"tries": was + 1, "at": utc(d.now())} | (first or {})
                if not self._keep_reading(item["leadId"], m["id"], was, tried):
                    continue
                messages = [x for x in item["messages"] if x["from"] != "step"]
                try:
                    got = read_reply(d.reader or d.model, d.second, messages[:messages.index(m)], m["text"], first)
                except LLMError:
                    return  # most likely the limit; it's tried again later
                self._keep_reading(item["leadId"], m["id"], was + 1, tried | got)

    def _keep_reading(self, lead_id: str, message_id: str, was: int, reading: dict) -> bool:
        """Whether it was saved: not when someone else has tried since `was`."""
        for n in range(4):
            if n:
                self.d.sleep(2)
            if rec := self.d.store.claim_outreach(lead_id, LOCK):
                m = next((x for x in rec["messages"] if x.get("id") == message_id), None)
                ours = m is not None and (m.get("reading") or {}).get("tries", 0) == was
                if ours:
                    m["reading"] = reading
                self.d.store.save_outreach(lead_id, rec, release=True)
                return ours
        return False

    def _read(self, rec: dict) -> None:
        if rec.get("booking"):
            # We stopped while HubSpot was booking, and it has no way to make a repeat safe.
            rec |= {"status": "needs_you", "needs": f"{rec['booking']} may or may not be booked: check your calendar, then answer or close.", "booking": ""}
            return
        if rec["pending"]:
            # We stopped mid-send last time. The same key makes sending it again safe while Resend remembers it.
            if self.d.now() - datetime.fromisoformat(rec["pending"]["at"]) > KEY_LIFE:
                rec |= {"status": "needs_you", "needs": "An email may or may not have gone out. Check Resend, then answer or close.", "pending": None}
                return
            deliver(self.d, rec)
        if rec["status"] == "booked" and not rec["state"]["crm_logged"]:
            # We stopped between booking and recording it.
            try:
                log_outcome(self.d, rec, "meeting_booked", rec["meeting"]["label"])
                rec["state"]["crm_logged"] = True
            except HandOver:
                pass  # the next check tries again
        new = self.d.mail.received(rec["replyTo"], set(rec["known"]))
        if not new:
            return self._quiet(rec)

        kept, was, people, why = len(rec["messages"]), rec["status"], [], ""
        for m in new:
            if m["answer"]:
                rec["known"].append(m["id"])
                self._step(rec, f"They {m['answer'] if m['answer'] != 'tentative' else 'tentatively accepted'} the invite")
                if m["answer"] == "declined":
                    why = "They declined the invite."
                continue
            self._note(rec, m)
            if m["auto"]:
                rec["known"].append(m["id"])
                self._step(rec, "Automatic reply, ignored")
            else:
                people.append(m)
        if any(m["forged"] for m in people):
            why = f"The last message may not be from {rec['contact']}: it failed the sender check."
        elif strangers := [m["from"] for m in people if not self._expected(m["from"], rec)]:
            why = f"{strangers[0]} answered instead of {rec['contact']}."
        if why:
            rec["known"] += [m["id"] for m in people]
            rec |= {"status": "needs_you", "needs": why}
        elif people:
            self.d.store.save_outreach(rec["leadId"], rec)  # so the dashboard shows the reply while the agent works on it
            try:
                ReplyRun(self.d, rec, people).run()
            except LLMError:
                if rec["status"] == was:  # the next check reads these again, so don't list them twice
                    ids = {m["id"] for m in people}
                    rec["messages"] = rec["messages"][:kept] + [m for m in rec["messages"][kept:] if m.get("id") not in ids and m.get("by") != "agent"]
                raise

    def _expected(self, sender: str, rec: dict) -> bool:
        """The person we wrote to. A test inbox may be shared, so there anyone at its own company may answer."""
        return same_inbox(sender, rec["to"]) or (rec["test"] and colleagues(sender, rec["to"]))

    def _note(self, rec: dict, m: dict) -> None:
        if any(x.get("id") == m["id"] for x in rec["messages"]):
            return  # we stopped while answering this one
        entry = {"id": m["id"], "from": "them", "text": m["text"], "at": m["at"]}
        if not same_inbox(m["from"], rec["to"]):
            entry["by"] = m["from"]
        rec["messages"].append(entry)
        if m["messageId"]:
            rec["lastMessageId"] = m["messageId"]

    def _step(self, rec: dict, text: str) -> None:
        rec["messages"].append({"from": "step", "text": text, "at": utc(self.d.now())})

    def _quiet(self, rec: dict) -> None:
        if rec["status"] != "waiting":
            return
        delivery = self.d.mail.status(rec["lastSent"])
        if why := UNDELIVERED.get(delivery):
            rec |= {"status": "needs_you", "needs": why, "delivery": delivery}
            return
        last = max(datetime.fromisoformat(m["at"]) for m in rec["messages"])
        if self.d.now() - last < timedelta(days=self.d.settings.quiet_days):
            return
        if rec["state"]["meeting_status"] == "pending_confirmation":
            # Session 4: someone who wanted to meet and then goes silent is worth a person's follow-up.
            rec |= {"status": "needs_you", "needs": f"They were interested, but haven't answered the times we offered for {self.d.settings.quiet_days} days."}
            return
        note = f"No reply for {self.d.settings.quiet_days} days"
        try:
            log_outcome(self.d, rec, "no_reply", note)
        except HandOver as e:
            rec |= {"status": "needs_you", "needs": str(e)}
            return
        rec["state"]["crm_logged"] = True
        rec["status"] = "closed"
        self._step(rec, note)

    # 3. A person deals with what was handed over
    def _handed_over(self, lead_id: str) -> dict:
        rec = self.d.store.claim_outreach(lead_id, LOCK)
        if not rec:
            raise NotAllowed("This conversation is being updated right now. Try again in a minute.")
        if rec["status"] != "needs_you":
            self.d.store.save_outreach(lead_id, rec, release=True)
            raise NotAllowed("This conversation isn't waiting for you.")
        return rec

    def reply(self, lead_id: str, text: str) -> dict:
        """You answer, and the agent takes it from there."""
        text = text.strip()
        if not text:
            raise NotAllowed("Write an answer first.")
        rec = self._handed_over(lead_id)
        try:
            subject = rec["subject"] if rec["subject"].lower().startswith("re:") else f"Re: {rec['subject']}"
            key = f"you-{lead_id}-{hashlib.sha256((rec['replyTo'] + rec['lastMessageId'] + text).encode()).hexdigest()[:32]}"
            rec["lastSent"] = self.d.mail.send(rec["to"], subject, text, key, rec["replyTo"], rec["lastMessageId"])
            rec["messages"].append({"from": "us", "text": text, "at": utc(self.d.now())})
            rec |= {"needs": "", "faults": 0, "status": "booked" if rec["meeting"] else "waiting"}
        finally:
            self.d.store.save_outreach(lead_id, rec, release=True)
        return rec

    def resolve(self, lead_id: str, action: str) -> dict:
        rec = self._handed_over(lead_id)
        self._step(rec, "You handed it back to the agent" if action == "resume" else "You closed it")
        rec |= {"needs": "", "faults": 0, "status": "closed" if action == "close" else "booked" if rec["meeting"] else "waiting"}
        self.d.store.save_outreach(lead_id, rec, release=True)
        return rec
