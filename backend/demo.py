"""The real backend with made-up data, for trying the dashboard with no keys and no network.

    python demo.py            starts http://localhost:8000 with fresh demo data every time

The API, the agent, the calendar and the storage are the real code. Only the outside world is replaced: the mailbox
(nothing is ever sent), the language model (a short script) and the search for new companies (two prepared ones).
Every company, person and address is invented and uses the reserved .example domain. Your .env is not read.
"""
import json
import threading
import time
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo

import uvicorn

from leaddesk import rubrics
from leaddesk.agent.agent import EMPTY_STATE, Deps
from leaddesk.agent.calendar_ import Calendar
from leaddesk.agent.outreach import Desk
from leaddesk.agent.times import label
from leaddesk.api import create_app
from leaddesk.config import Settings
from leaddesk.drafts.draft import draft
from leaddesk.drafts.reviews import by_rule, review
from leaddesk.llm import LLMError
from leaddesk.mail.mail import utc
from leaddesk.pipeline import pipeline
from leaddesk.storage.store import Store

SENDER = "Demo Sender"
INBOX = "test-inbox@desk.example"
NOW = datetime.now(timezone.utc).replace(second=0, microsecond=0)
REPLY_AFTER = 8  # seconds until the made-up prospect answers

SIGNALS = ["enterprise", "compliance", "growth", "certGap", "sensitive", "cloud"]
VERDICT = {"S": "strong", "P": "partial", "N": "none"}
PAGE = {"enterprise": "customers", "compliance": "careers", "growth": "careers", "certGap": "security", "sensitive": "", "cloud": "careers"}

# company, sector, stage, funded days ago, headcount, one line, verdicts in SIGNALS order, contact, title, rung, quotes for enterprise, compliance and sensitive
COMPANIES = [
    ("Ledgerloom", "Finance automation", "Series B", 12, 130, "Month-end close software for finance teams.", "SSSSSP", "Kavya Nair", "Head of Security", 1,
     "Used by finance teams at three listed manufacturers.", "Hiring: Compliance Manager to lead our SOC 2 programme.", "We process general ledgers and bank statements."),
    ("Orbitpay", "Payments infrastructure", "Series B", 19, 160, "Payout APIs for marketplaces.", "SSSSSS", "Rohan Bedi", "CISO", 1,
     "Powers payouts for two of the ten largest marketplaces in India.", "SOC 2 Type I audit is in progress.", "We store beneficiary bank details."),
    ("Clinica Cloud", "Health software", "Series A", 25, 60, "Scheduling and records for clinic chains.", "SPSSSS", "Dr. Anya Rao", "CTO", 3,
     "Live in 140 clinics across four hospital groups.", "We follow HIPAA-aligned practices.", "Patient records are encrypted at rest."),
    ("Haulwise", "Logistics software", "Series B", 31, 210, "Freight planning for manufacturers.", "SPSSPS", "Vikram Sethi", "VP Engineering", 3,
     "Trusted by enterprise shippers in nine countries.", "Security questionnaires answered on request.", "Shipment and invoice data."),
    ("Peoplegrid", "HR software", "Series A", 9, 45, "Payroll and leave for shift workers.", "PSSSSS", "Meher Kapoor", "Co-founder and CTO", 3,
     "Built for employers with 500+ shift workers.", "Our first ISO 27001 audit is planned for this year.", "We hold salary and identity records."),
    ("Signalnest", "Customer analytics", "Series C", 40, 320, "Product analytics for B2B software.", "SSPSPS", "Leena Thomas", "Head of Compliance", 1,
     "Enterprise plan with SSO, audit logs and a dedicated manager.", "Open role: GRC Analyst.", "Event data can include user identifiers."),
    ("Vaultbridge", "Cybersecurity", "Series B", 47, 95, "Secrets management for platform teams.", "SSSPSS", "Farhan Ali", "Head of Security", 1,
     "Chosen by security teams at two private banks.", "SOC 2 Type II in observation period.", "We hold production credentials."),
    ("Formline", "Workflow automation", "Series A", 22, 38, "Approvals and forms for operations teams.", "PSSSPS", "Ishita Bose", "Founder and CEO", 4,
     "Used by operations teams at growing companies.", "Hiring a security lead to start our SOC 2 work.", "Forms may contain employee data."),
    ("Kiteworks Labs", "Developer tools", "Series B", 55, 110, "Preview environments for every pull request.", "SPSSPS", "Dev Malhotra", "VP Engineering", 3,
     "Enterprise tier with private deployments.", "See our security overview.", "Source code is processed in isolated runners."),
    ("Lendora", "Lending software", "Series B", 61, 150, "Loan servicing for non-bank lenders.", "SSSSSN", "Priyanka Das", "Head of Compliance", 1,
     "Servicing loans for 40 regulated lenders.", "Compliance Manager wanted: ISO 27001 readiness.", "We process borrower KYC documents."),
    ("Tallyroute", "Sales software", "Series A", 33, 52, "Territory planning for field sales.", "SSSSNS", "Nikhil Jain", "CTO", 3,
     "Field teams at three consumer goods companies run on it.", "SOC 2 is on our roadmap for the coming quarter.", ""),
    ("Quillstack", "Legal software", "Series A", 44, 41, "Contract review for in-house legal teams.", "SSSSSP", "Sara Fernandes", "Founder and CEO", 4,
     "In use at legal departments of listed companies.", "We are preparing for a SOC 2 Type I audit.", "Contracts are confidential by default."),
    ("Gridmint", "Energy software", "Series B", 70, 175, "Metering analytics for utilities.", "SPSSSS", "Arvind Menon", "Head of IT", 2,
     "Deployed at four state utilities.", "Vendor security documents on request.", "Household consumption data."),
    ("Carefern", "Health software", "Series B", 16, 140, "Remote monitoring for cardiology teams.", "SSSPSS", "Tara Iyer", "Head of Compliance", 1,
     "Working with eleven hospital networks.", "ISO 27001 certified; SOC 2 Type II next.", "Device readings are linked to patients."),
    ("Bluetrellis", "Supply chain software", "Series A", 28, 47, "Supplier onboarding for retailers.", "SSSSPS", "Aman Gill", "CTO", 3,
     "Retail groups onboard 2,000 suppliers a month with it.", "We're building our compliance programme.", "Supplier tax and bank details."),
    ("Northquay", "Insurance software", "Series C", 52, 400, "Claims handling for insurers.", "SSPSSP", "Ritika Shah", "CISO", 1,
     "Six of the top twenty insurers.", "Hiring: Information Security Auditor.", "Claims contain medical and bank records."),
    ("Stackharbor", "Cloud cost software", "Series A", 14, 34, "Cloud spend reports engineers read.", "PNSSNS", "Joel Mathew", "Founder and CEO", 4,
     "Plans for larger engineering teams.", "", ""),
    ("Mosaic Desk", "Support software", "Series A", 36, 58, "Shared inbox for support teams.", "PPSPPN", "", "", 0,
     "Business plan for teams over 50.", "Security page last updated this year.", "Customer emails and attachments."),
    ("Fieldnote", "Construction software", "Series B", 64, 120, "Site reports for contractors.", "PNSPNP", "Gaurav Arora", "Director of Infrastructure", 2,
     "Used on large commercial sites.", "", ""),
    ("Plumeline", "Marketing software", "Series A", 20, 29, "Campaign calendars for small teams.", "NNSPNN", "", "", 0, "", "", ""),
    ("Driftkit", "Design software", "Series A", 58, 22, "Moodboards for design studios.", "NNPPNN", "", "", 0, "", "", ""),
]
# Days since each first email or rejection.
EMAILED = {"Orbitpay": 4, "Lendora": 11, "Vaultbridge": 24, "Signalnest": 5, "Gridmint": 8, "Clinica Cloud": 2, "Haulwise": 3, "Bluetrellis": 1.3, "Northquay": 9,
           "Kiteworks Labs": 30, "Tallyroute": 19, "Quillstack": 27, "Formline": 5}
# Only a demo run finds these two.
FRESH = [
    ("Copperleaf", "Procurement software", "Series B", 3, 145, "Spend approvals for mid-size companies.", "SSSSSP", "Neha Kulkarni", "Head of Security", 1,
     "Procurement teams at five listed companies use it daily.", "Hiring: GRC Lead to run our first SOC 2 audit.", "We process supplier contracts and invoices."),
    ("Marlowe AI", "Meeting software", "Series A", 5, 36, "Searchable notes for client meetings.", "PNSSPS", "Om Prakash", "Founder and CEO", 4,
     "Team plans for consulting firms.", "", "Recordings of client meetings."),
]


def slug(name: str) -> str:
    return name.lower().replace(" ", "-")


def make_lead(row: tuple, run: int) -> dict:
    name, sector, stage, days, heads, line, verdicts, who, title, rung, enterprise, compliance, sensitive = row
    site = f"{slug(name)}.example"
    funded = (NOW - timedelta(days=days)).date()
    said = {"enterprise": enterprise, "compliance": compliance, "sensitive": sensitive,
            "growth": f"Announced its {stage} on {funded:%d %b %Y}.", "certGap": "Security page names no SOC 2 or ISO 27001 report.", "cloud": "Engineering roles ask for AWS and Kubernetes."}
    certified = compliance.startswith("ISO 27001 certified")
    if certified:
        said["certGap"] = "ISO 27001 certified, renewed every year."
    signals = {}
    for key, v in zip(SIGNALS, verdicts, strict=True):
        signals[key] = {"verdict": VERDICT[v]} | ({"evidence": said[key], "source": f"https://{site}/{PAGE[key]}"} if v != "N" and said[key] else {})
    band = rubrics.band(rubrics.score(signals))
    pages: dict[str, list[str]] = {"/": []}
    for key in SIGNALS:
        if signals[key].get("evidence"):
            pages.setdefault(f"/{PAGE[key]}", []).append(key)
    contact = None
    if who:
        first, last = who.replace("Dr. ", "").lower().split()
        contact = {"name": who.replace("Dr. ", ""), "title": title, "email": f"{first}.{last}@{site}" if band == "qualify" else "", "rung": rung, "foundBy": "Hunter" if days % 2 else "Apollo",
                   "career": {"roleSince": (NOW - timedelta(days=200 + days * 5)).strftime("%Y-%m")}, "research": []}
        if days % 3 == 1:
            contact["research"] = [{"kind": "priority", "note": "Spoke about shortening vendor security reviews", "quote": "Security reviews should take days, not months",
                                    "url": f"https://conference.example/{slug(name)}", "date": (NOW - timedelta(days=days + 20)).date().isoformat()}]
    lead = {"id": slug(name), "runId": run, "company": name, "domain": site, "sector": sector, "stage": stage, "stageEstimated": False, "fundedOn": funded.isoformat(),
            "fundingSource": ["TechCrunch", "Google News RSS", "Inc42"][days % 3], "newsUrl": f"https://news.example/{slug(name)}", "headcount": heads, "oneLiner": line, "certified": certified,
            "signals": signals, "contact": contact, "contactNote": None, "fetches": [{"path": p, "found": f} for p, f in pages.items()]}
    if not contact:
        lead["contactNote"] = "Score under 40: contact search skipped." if band == "drop" else "Nobody on the contact ladder was found. Look them up by hand."
    if band == "qualify" and contact:
        lead["draft"] = draft(lead, SENDER)
    return lead


ZONE = ZoneInfo("Asia/Kolkata")


def ago(days: float, hours: float = 0) -> str:
    return utc(NOW - timedelta(days=days, hours=hours))


def next_slot(days: int, hour: int) -> datetime:
    t = (NOW.astimezone(ZONE) + timedelta(days=days)).replace(hour=hour, minute=0)
    while t.weekday() > 4:
        t += timedelta(days=1)
    return t


SETTINGS = Settings(groq_key="demo", resend_key="demo", reply_domain="reply.example", test_inbox=INBOX, test_mode=True, sender_name=SENDER,
                    allowed_origins=["http://localhost:5173", "http://127.0.0.1:5173", "http://localhost:4173"])


def seed(store: Store) -> None:
    runs = [(41, 1), (33, 2), (25, 3), (18, 4), (12, 5), (6, 6), (2, 7), (0.2, 8)]
    for i, row in enumerate(COMPANIES):
        # Found by a run after the funding news and before the first email. Run 4 failed, so it found nobody.
        able = [n for days, n in runs if n != 4 and days <= row[3] and days >= EMAILED.get(row[0], 0)]
        lead = make_lead(row, able[-1] if row[0] in EMAILED else able[-1 - i % min(3, len(able))])
        store.save_lead(lead["runId"], lead["id"], lead)
        store.mark_seen(lead["id"], rubrics.band(rubrics.score(lead["signals"])))
    for days, n in runs:
        store.start_run()
        found = [x for x in store.leads() if x["runId"] == n]
        fit = sum(bool(x.get("draft")) for x in found)
        failed = n == 4
        stats = {"stories": 0} if failed else {
            "stories": 170 + n * 9, "shortlisted": len(found) + 2, "saved": len(found), "fit": fit, "target": 3, "passes": 1 + n % 2, "noWebsite": 1, "unreadable": n % 2, "notB2b": 1 - n % 2,
            "pageCalls": 4 * len(found), "apolloReveals": 0, "hunterSearches": 1 + n % 2, "tavily/credits": 11 + n, "groq/openai/gpt-oss-120b/in": 3400 * fit, "groq/openai/gpt-oss-120b/out": 900 * fit, "certified": sum(x["certified"] for x in found),
            "news/Google News RSS/stories": 120 + n * 6, "news/Google News RSS/shortlisted": 2, "news/Google News RSS/qualified": fit // 2, "news/TechCrunch/stories": 20, "news/TechCrunch/shortlisted": 2,
            "news/TechCrunch/qualified": fit - fit // 2, "news/Inc42/stories": 30 + n * 3, "news/Inc42/shortlisted": len(found) - 2 if len(found) > 2 else 0, "news/Inc42/qualified": 0,
            "ms/news": 5200, "times/news": 1, "ms/site": 9000 + n * 400, "times/site": 5, "ms/pages": 16000, "times/pages": 4, "ms/contact": 3900, "times/contact": 3, "ms/draft": 5800 * max(fit, 1), "times/draft": fit}
        error = "Tavily didn't answer (ReadTimeout)" if failed else None
        store.log(n, "Demo data: this run is made up")
        for x in found:
            points = rubrics.score(x["signals"])
            store.log(n, f"{x['company']} ({x['domain']}): {points}, {rubrics.band(points)}")
        if not failed:
            store.log(n, "Fernhollow: couldn't confirm its website, skipped")
        store.finish_run(n, "failed" if failed else "done", stats, error)
        begun = NOW - timedelta(days=days)
        store._exec("UPDATE runs SET started_at=?, finished_at=? WHERE id=?", (begun.isoformat(), (begun + timedelta(seconds=9 if failed else 48 + n * 7)).isoformat(), n))

    def talk(name: str, days: float, status: str, *messages, needs: str = "", state: dict | None = None, edit=None, why: str = "", **more) -> None:
        lead = store.lead(slug(name))
        body = lead["draft"]["body"]
        said = edit(body) if edit else body
        rec = {"leadId": lead["id"], "company": lead["company"], "contact": lead["contact"]["name"], "title": lead["contact"]["title"], "to": INBOX, "test": True,
               "replyTo": f"{lead['id']}-demo@reply.example", "subject": lead["draft"]["subject"], "approvedAt": ago(days), "status": status, "needs": needs, "state": {**EMPTY_STATE, **(state or {})},
               "messages": [{"from": "us", "text": said, "at": ago(days)}, *messages], "known": [m["id"] for m in messages if "id" in m], "offered": [], "pending": None, "faults": 0, "lastSent": "demo", "lastMessageId": "", "meeting": None, **more}
        store.create_outreach(lead["id"], rec, 0)
        made = review(lead, said, why, ago(days))
        store.save_review(lead["id"], made | ({"changes": by_rule(made)} if made["action"] == "edited" else {}))

    them = lambda text, days: {"from": "them", "text": text, "at": ago(days), "id": f"d{days}", "by": INBOX}  # noqa: E731
    us = lambda text, days: {"from": "us", "text": text, "at": ago(days)}  # noqa: E731
    step = lambda text, days: {"from": "step", "by": "agent", "text": text, "at": ago(days)}  # noqa: E731
    booked = {"reply_status": "interested", "calendar_checked": True, "meeting_status": "confirmed", "crm_logged": True}
    meet = lambda start, room: {"start": start.isoformat(), "end": (start + timedelta(minutes=15)).isoformat(), "label": label(start, SETTINGS.timezone), "meet": f"https://meet.example/{room}"}  # noqa: E731
    shorter = lambda b: b.replace("so the audit doesn't eat engineering time.", "so your team keeps shipping.").replace("Would a 15-minute look be useful?", "Open to 15 minutes next week?")  # noqa: E731
    opening = lambda b: "\n\n".join([b.split("\n\n")[0], "Your open compliance role made me write. Whoever you hire will spend the first months collecting evidence by hand.", *b.split("\n\n")[2:]])  # noqa: E731

    a, b, past = next_slot(1, 15), next_slot(3, 11), NOW - timedelta(days=16)
    talk("Orbitpay", 4, "booked", them("Good timing. Could we speak this week? Afternoons are best.", 3.2), step("Checked the calendar for open times", 3.1999), us(f"Happy to talk.\n\n- {label(a, SETTINGS.timezone)}\n\nDoes that work?", 3.1998),
         them("That works.", 2.6), step(f"Booked {label(a, SETTINGS.timezone)}", 2.5999), us(f"You're booked for {label(a, SETTINGS.timezone)}. The invite is attached.", 2.5997), state=booked, meeting=meet(a, "orbitpay"))
    talk("Lendora", 11, "booked", them("Yes, we start ISO 27001 readiness in January. What do you need from us?", 9), step("Checked the calendar for open times", 8.9999), us("Nothing to prepare. Here are some times.", 8.9998), them("Take the later one.", 6),
         step(f"Booked {label(b, SETTINGS.timezone)}", 5.9999), state=booked, meeting=meet(b, "lendora"), edit=opening, why="Lead with the open role, it is the strongest signal")
    talk("Vaultbridge", 24, "booked", them("Happy to chat, we are mid-observation for Type II.", 22), step("Booked a call", 21), state=booked, meeting=meet(past, "vaultbridge"))
    talk("Signalnest", 5, "needs_you", them("Before we talk, can you send your data processing agreement and confirm where our audit evidence is stored?", 0.3), step("Handed to you", 0.29),
         needs="They asked for a data processing agreement and where evidence is stored. That needs a person.", state={"reply_status": "interested"})
    talk("Gridmint", 8, "needs_you", needs="The email bounced. Check the address.", delivery="bounced")
    talk("Clinica Cloud", 2, "waiting", them("Interesting. Does this cover HIPAA as well, or only SOC 2?", 1.1), step("Answered from the approved facts", 1.0999), us("I don't have the detail on that to hand. A 15-minute call would settle it. Would that help?", 1.0997),
         state={"reply_status": "interested"}, edit=shorter, why="Less salesy ask")
    talk("Haulwise", 3, "waiting")
    talk("Bluetrellis", 1.3, "waiting")
    talk("Northquay", 9, "waiting", them("I am out of the office until Monday.", 8.9), step("Automatic reply, ignored", 8.89))
    talk("Kiteworks Labs", 30, "closed", step("No reply for 14 days", 16), state={"crm_logged": True})
    talk("Tallyroute", 19, "closed", them("Thanks, but we signed with another vendor last month.", 17), step("Recorded as not interested", 16.99), state={"reply_status": "not_interested", "crm_logged": True})
    talk("Quillstack", 27, "closed", step("No reply for 14 days", 13), state={"crm_logged": True}, edit=shorter, why="Too long for a founder")
    lead = store.lead("formline")
    store.save_review("formline", review(lead, None, "The quote is from an old job post. Check the evidence first.", ago(5)) | {"changes": [{"label": "accuracy", "note": "Used an out-of-date job post"}]})


# part of a reply, how the agent's model reads it, how the second one does
READINGS = [
    ("data processing agreement", ("needs_more_info", "Asks for a contract document and where evidence is stored before talking.", "Before we talk"),
     ("hesitant", "Sets conditions before agreeing to a call.", "Before we talk")),
    ("cover HIPAA", ("needs_more_info", "Asks whether another framework is covered.", "Does this cover HIPAA as well"), ("interested", "Says it is interesting and asks about scope.", "Interesting")),
    ("signed with another vendor", ("not_interested", "Has already chosen another vendor.", "we signed with another vendor last month"),
     ("not_interested", "Went with someone else.", "signed with another vendor")),
    ("mid-observation", ("interested", "Happy to talk while their audit is running.", "Happy to chat"), ("not_interested", "Already has an audit under way.", "we are mid-observation for Type II")),
]


class DemoMail:
    """A mailbox that never leaves this process. Some seconds after a first email or an offer of times, the prospect answers."""

    def __init__(self):
        self.lock, self.due, self.count = threading.Lock(), [], 0  # due: (when, address, message)

    def address_for(self, conversation: str) -> str:
        return f"{conversation}@reply.example"

    def send(self, to, subject, text, key, reply_to, in_reply_to="", invite="") -> str:
        if invite or "booked for" in text:
            return "demo"
        answer = "The first one works for me." if "Do any of these work?" in text or "Does that work?" in text else "This is on our list for next quarter. When could we talk?"
        with self.lock:
            self.count += 1
            mid = f"demo-{self.count}"
            self.due.append((time.monotonic() + REPLY_AFTER, reply_to, {"id": mid, "messageId": f"<{mid}@desk.example>", "from": to, "text": answer, "auto": False, "answer": "", "forged": False, "zone": "+05:30"}))
        return "demo"

    def received(self, address, skip, wrote_to="") -> list[dict]:
        with self.lock:
            return [{**m, "at": utc(datetime.now(timezone.utc))} for when, to, m in self.due if to == address and when <= time.monotonic() and m["id"] not in skip]

    def status(self, email_id) -> str:
        return "delivered"

    def watch(self, url) -> None:
        pass

    @contextmanager
    def listen(self):
        told = set()

        def new() -> set[str]:
            with self.lock:
                fresh = [(m["id"], to) for when, to, m in self.due if when <= time.monotonic() and m["id"] not in told]
            told.update(i for i, _ in fresh)
            return {to for _, to in fresh}

        yield new


class DemoModel:
    """Follows a short script: offer times when asked, book the one they pick."""

    def __init__(self, second: bool = False):
        self.second = second

    def json(self, system, text, schema, tries=1) -> dict:
        if "label" in schema["properties"]:
            reply = json.loads(text)["newestReply"]
            return next((dict(zip(("label", "reason", "words"), r[2 if self.second else 1], strict=True)) for r in READINGS if r[0] in reply), None) or {
                "label": "interested", "reason": "Asks for a time to talk or accepts one.", "words": reply.split(". ")[-1]}
        if "hook" not in schema["properties"]:
            raise LLMError("the demo has no language model")  # the plain rules label an edit instead
        lead = json.loads(text)
        quote = next((e for e in lead["evidence"] if e["signal"] == "compliance"), lead["evidence"][0])["quote"]
        return {"subject": f"{lead['company']} and the next security review", "hook": "Demo rewrite from the evidence",
                "body": f"Your site says: \"{quote}\" For a team of your size, collecting the evidence usually takes longer than agreeing the policies.\n\n"
                        f"Sprinto connects to the cloud and HR tools {lead['company']} already uses and maps them to the controls, so you start with a list of real gaps.\n\nWould a 15-minute call be useful?"}

    def turn(self, system, tools, messages) -> dict:
        brief = json.loads(messages[0]["content"])
        offered = brief["state"]["times_proposed"]
        if len(messages) == 1:
            picked = offered and brief["state"]["meeting_status"] == "pending_confirmation"
            name, args = "check_calendar", {"start": offered[0]["start"] if picked else None}
            if "book_meeting" not in {t["name"] for t in tools}:
                name, args = "keep_waiting", {"reason": "The meeting is booked."}
        else:
            heard = json.loads(messages[-1]["content"])
            if heard.get("result") == "free":
                name, args = "book_meeting", {"start": heard["start"]}
            elif heard.get("open_times"):
                name, args = "propose_times", {"message": "Glad it's useful. Here are some times for a short call.", "times": [t["start"] for t in heard["open_times"][:3]]}
            else:
                name, args = "ask_human", {"reason": "The demo script doesn't cover this. Answer them yourself."}
        return {"role": "assistant", "content": "", "tool_calls": [{"id": f"c{len(messages)}", "type": "function", "function": {"name": name, "arguments": json.dumps(args)}}]}


def demo_run(settings, store, run_id, client=None) -> None:
    """Stands in for pipeline.run: no searches, two prepared companies."""
    say = lambda line: (store.log(run_id, line), time.sleep(0.9))  # noqa: E731
    say("Demo run: no real searches are made")
    say("Shortlist: 2 new Series A to C companies")
    saved = fit = 0
    for row in FRESH:
        lead = make_lead(row, run_id)
        if store.lead(lead["id"]):
            say(f"{lead['company']}: already in your list, skipped")
            continue
        say(f"{lead['company']}: opening its website")
        points = rubrics.score(lead["signals"])
        store.save_lead(run_id, lead["id"], lead)
        saved, fit = saved + 1, fit + bool(lead.get("draft"))
        say(f"{lead['company']} ({lead['domain']}): {points}, {rubrics.band(points)}")
    store.finish_run(run_id, "done", {"stories": 2, "shortlisted": 2, "saved": saved, "fit": fit, "target": 3, "passes": 1, "ms/news": 900, "times/news": 1})
    store.log(run_id, "Run finished")


def build():
    store = Store(":memory:")
    seed(store)
    calendar = Calendar(store.outreach, "", SETTINGS.timezone)
    desk = Desk(Deps(SETTINGS, store, DemoMail(), calendar, DemoModel(), now=lambda: datetime.now(timezone.utc), sleep=time.sleep, second=DemoModel(second=True)))
    for _ in range(3):
        desk._understand(60, None)  # the replies made up above
    pipeline.run = demo_run
    return create_app(SETTINGS, store=store, desk=desk)


if __name__ == "__main__":
    print("Demo data only. Nothing is searched, sent or booked outside this program.")
    uvicorn.run(build(), port=8000)
