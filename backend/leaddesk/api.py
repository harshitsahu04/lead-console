"""HTTP API the dashboard reads.

GET  /health      which keys are set and whether a run is going (no key needed)
GET  /leads       every lead found so far, newest first (the dashboard's Lead[] shape)
POST /runs        run the pipeline (in the background locally; inside the request on Vercel)
GET  /runs/latest the newest run, with its log
GET  /runs/{id}   one run

GET  /outreach               every conversation, and whether sending is set up
GET  /outreach/stream        the same again whenever it changes, answering replies within seconds meanwhile
POST /runs/{id}/dispatch     in test mode, send the best drafts now that this run is over
POST /leads/{id}/send        a person approved this email: send it
POST /leads/{id}/draft       have the model write a waiting draft again, after researching the person if we haven't
POST /leads/{id}/email       one named person's address at that company, from Hunter; nothing is saved
POST /leads/{id}/contact     find a saved lead's contact again, or take the one a person typed in, then draft
POST /outreach/check         read new replies and let the agent act on them
POST /outreach/{id}/reply    a person answers; the agent takes the next reply
POST /inbound/{token}        makes the backend look for replies: Resend when one arrives, Supabase every 5 minutes
GET  /reviews                what people did with the drafts; POST /leads/{id}/reject, DELETE /leads/{id}/review
GET  /runs                   recent runs and their numbers
POST /outreach/{id}/resolve  a person dealt with a handed-over conversation: resume or close it

When DESK_KEY is set, every route but /health needs the header `x-desk-key: <DESK_KEY>`.
On Vercel DESK_KEY is required, because the leads hold real people's names and emails and a run
uses up Tavily, Apollo and Hunter credits. PUBLIC_ACCESS=true turns the check off, for everyone.

Run it locally with: uvicorn leaddesk.api:create_app --factory --port 8000
"""
import contextlib
import hmac
import logging
import threading
import time
from contextlib import asynccontextmanager
from datetime import datetime, timezone
from typing import Literal

import httpx
from fastapi import Depends, FastAPI, Header, HTTPException, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse, StreamingResponse
from pydantic import BaseModel, Field

from .agent.agent import Deps
from .agent.calendar_ import Calendar
from .agent.outreach import EMAIL, Desk, NotAllowed
from .agent.scheduling import HubSpotCalendar
from .config import Settings
from .drafts.draft import compose
from .drafts.reviews import label, review
from .live import Watcher, stream
from . import rubrics
from .llm import Groq, LLMError
from .mail.gmail import Gmail
from .mail.mail import MailError, Resend, utc
from .pipeline import pipeline
from .pipeline.contact import doubt, meaning
from .pipeline.clients import Hunter, Tavily
from .pipeline.person import research
from .storage.hubspot import CrmStore, HubSpot, HubSpotError
from .storage.store import Store


def make_mail(settings: Settings) -> Resend | Gmail:
    if settings.uses_gmail:
        return Gmail(settings.gmail_address, settings.gmail_password, settings.sender_name)
    return Resend(settings.resend_key, settings.sender, send_key=settings.resend_send_key, reply_domain=settings.reply_domain)


def make_store(settings: Settings):
    """Leads in HubSpot when its key is set; run logs and the agent's conversations always in the local store."""
    local = local_store(settings)
    return CrmStore(local, HubSpot(settings.hubspot_key)) if settings.hubspot_key else local


def make_calendar(settings: Settings, store) -> Calendar | HubSpotCalendar:
    own = Calendar(store.outreach, settings.calendar_ics_url, settings.timezone)
    if not settings.hubspot_key or settings.hubspot_page == "off":
        return own
    return HubSpotCalendar(HubSpot(settings.hubspot_key), own, settings.timezone, settings.meeting_minutes, settings.hubspot_page)


def local_store(settings: Settings):
    if settings.supabase_url and settings.supabase_key:
        from .storage.supa import SupabaseStore

        return SupabaseStore(settings.supabase_url, settings.supabase_key)
    return Store(settings.db_path)


class Email(BaseModel):
    subject: str
    body: str
    why: str = ""  # what the person changed and why


class Reason(BaseModel):
    why: str


class Answer(BaseModel):
    text: str


class Person(BaseModel):
    name: str
    title: str
    email: str
    foundBy: Literal["You", "Hunter"] = "You"  # Hunter when the button found the address: the agent says so if they ask
    note: str = Field("", max_length=300)


class Name(BaseModel):
    name: str


class Resolution(BaseModel):
    action: Literal["resume", "close"]


def without_inbox(rec: dict) -> dict:
    """A conversation without the test inbox's address, or a colleague's there: the dashboard can be public."""
    if not rec.get("test"):
        return rec
    messages = [{k: v for k, v in m.items() if k != "by" or "@" not in v} for m in rec.get("messages") or []]
    return rec | {"to": "", "messages": messages}


def create_app(settings: Settings | None = None, store=None, client=None, desk: Desk | None = None) -> FastAPI:
    settings = settings or Settings.from_env()
    logging.getLogger("httpx").setLevel(logging.WARNING)  # it logs every address in full, and some are private
    state: dict = {"store": store, "desk": desk}
    running = threading.Lock()

    opening = threading.Lock()

    def get_store():
        # Built on first use, so a missing setting shows up as a clear error instead of a crash at start.
        # The dashboard's first two requests arrive together; the second waits for the first to finish setting up.
        with opening:
            if state["store"] is None:
                if settings.on_vercel and not (settings.supabase_url and settings.supabase_key):
                    raise HTTPException(503, "Set SUPABASE_URL and SUPABASE_SECRET_KEY in the Vercel project.")
                store = make_store(settings)
                store.mark_stale_runs()
                if settings.hubspot_key:
                    store.prepare()
                state["store"] = store
        return state["store"]

    def check_key(x_desk_key: str | None = Header(default=None)):
        if settings.public_access:
            return
        if not settings.desk_key:
            if settings.on_vercel:
                raise HTTPException(503, "Set DESK_KEY in the Vercel project first.")
            return
        # Compared as bytes: compare_digest refuses text with accents, which would be a crash instead of a wrong key.
        if not x_desk_key or not hmac.compare_digest(x_desk_key.encode(), settings.desk_key.encode()):
            raise HTTPException(401, "Wrong or missing desk key.")

    def get_desk() -> Desk:
        if state["desk"] is None:
            missing = settings.missing_for_sending()
            if missing:
                raise HTTPException(400, f"Sending isn't set up yet. Still missing: {', '.join(missing)}.")
            st = get_store()
            state["desk"] = Desk(Deps(
                settings, st, make_mail(settings), make_calendar(settings, st),
                Groq(settings.groq_key, settings.groq_model, spare=settings.second_model), now=lambda: datetime.now(timezone.utc), sleep=time.sleep,
                reader=Groq(settings.groq_key, settings.groq_model, effort="low", room=1500), second=Groq(settings.groq_key, settings.second_model, effort="low", room=1500)))
        return state["desk"]

    @asynccontextmanager
    async def lifespan(_: FastAPI):
        # Locally this process checks for replies itself. On Vercel, Resend and Supabase call POST /inbound/{token} instead.
        stop = threading.Event()

        def loop():
            while not stop.wait(settings.reply_check_minutes * 60):
                try:
                    for line in get_desk().check()["errors"]:
                        logging.getLogger("uvicorn.error").warning("Reply check: %s", line)
                except Exception:  # keep checking; the next round may work
                    logging.getLogger("uvicorn.error").exception("Reply check failed")

        if not settings.on_vercel and not settings.missing_for_sending():
            threading.Thread(target=loop, daemon=True).start()
        yield
        stop.set()

    app = FastAPI(title="Sprinto lead desk API", version="0.3.0", lifespan=lifespan)
    app.add_middleware(CORSMiddleware, allow_origins=settings.allowed_origins, allow_methods=["GET", "POST", "DELETE"], allow_headers=["*"])

    from .storage.supa import SupabaseError, key_kind

    @app.exception_handler(SupabaseError)
    def supabase_failed(_: Request, exc: SupabaseError):
        # Say what Supabase said, so the dashboard shows the reason instead of a bare 500.
        return JSONResponse(status_code=502, content={"detail": str(exc)})

    @app.exception_handler(HubSpotError)
    @app.exception_handler(MailError)
    @app.exception_handler(LLMError)
    def service_failed(_: Request, exc: Exception):
        return JSONResponse(status_code=502, content={"detail": str(exc)})

    @app.exception_handler(NotAllowed)
    def not_allowed(_: Request, exc: NotAllowed):
        return JSONResponse(status_code=409, content={"detail": str(exc)})

    @app.get("/health")
    def health():
        return {"crm": "hubspot" if settings.hubspot_key else "local", "tavily": bool(settings.tavily_key), "groq": bool(settings.groq_key), "mail": "gmail" if settings.uses_gmail else "resend" if settings.resend_key else "not set", "sending": not settings.missing_for_sending(), "testMode": settings.test_mode,
                "apollo": bool(settings.apollo_key), "hunter": bool(settings.hunter_key), "revealEmails": settings.apollo_reveal_emails,
                "storage": "supabase" if settings.supabase_url and settings.supabase_key else "sqlite",
                "supabaseKey": key_kind(settings.supabase_key) if settings.supabase_url else "not used", "deskKey": bool(settings.desk_key) and not settings.public_access}

    @app.get("/leads", dependencies=[Depends(check_key)])
    def leads():
        return [x | {"icp": rubrics.icp(x, settings.accept_certified)} for x in get_store().leads()]

    @app.post("/runs", status_code=202, dependencies=[Depends(check_key)])
    def start_run():
        st = get_store()
        if not running.acquire(blocking=False):
            raise HTTPException(409, "A run is already going.")
        if st.is_running():
            running.release()
            raise HTTPException(409, "A run is already going.")
        run_id = st.start_run()

        def work():
            try:
                pipeline.run(settings, st, run_id, client=client)
            finally:
                running.release()

        if settings.on_vercel:
            work()  # a serverless function can't keep working after it answers, so the request waits
        else:
            threading.Thread(target=work, daemon=True).start()
        return st.run(run_id)

    @app.get("/runs", dependencies=[Depends(check_key)])
    def runs():
        return get_store().run_history()

    @app.get("/runs/latest", dependencies=[Depends(check_key)])
    def latest():
        r = get_store().run()
        if not r:
            raise HTTPException(404, "No runs yet.")
        return r

    @app.get("/runs/{run_id}", dependencies=[Depends(check_key)])
    def one(run_id: int):
        r = get_store().run(run_id)
        if not r:
            raise HTTPException(404, "No such run.")
        return r

    @app.post("/runs/{run_id}/dispatch", dependencies=[Depends(check_key)])
    def dispatch(run_id: int):
        last = get_store().run()
        if not last or last["id"] != run_id or last["status"] == "running":
            raise HTTPException(409, "Only the latest run can send its drafts, once it's over.")
        if settings.missing_for_sending():
            return {"target": 0, "sent": 0, "errors": []}
        return get_desk().dispatch(run_id)

    @app.get("/outreach/stream", dependencies=[Depends(check_key)])
    def live():
        return StreamingResponse(stream(Watcher(get_desk()), outreach), media_type="text/event-stream", headers={"cache-control": "no-cache, no-transform", "x-accel-buffering": "no"})

    @app.get("/outreach", dependencies=[Depends(check_key)])
    def outreach():
        hidden = ("known", "offered", "pending", "faults", "lastSent", "lastMessageId", "replyTo", "answers")  # bookkeeping the dashboard has no use for
        items = [without_inbox({k: v for k, v in r.items() if k not in hidden}) for r in get_store().outreach()]
        demo = settings.test_inbox.endswith(".example")  # how the dashboard knows the demo; that ending is never a real inbox
        return {"items": items, "missing": settings.missing_for_sending(), "testMode": settings.test_mode, "testInbox": settings.test_inbox if settings.test_mode and demo else "",
                "autoSend": settings.auto_send if settings.test_mode else 0, "sender": settings.sender_name}

    def rejected(lead_id: str) -> bool:
        return any(r["id"] == lead_id and r["action"] == "rejected" for r in get_store().reviews())

    def sent(lead_id: str) -> bool:
        return any(r["leadId"] == lead_id and r["status"] != "failed" for r in get_store().outreach())

    def send_checked(lead_id: str, email: Email) -> dict:
        desk = get_desk()
        if rejected(lead_id):
            raise NotAllowed("This draft was rejected. Undo that first.")
        return desk.send(lead_id, email.subject, email.body, email.why)

    @app.get("/reviews", dependencies=[Depends(check_key)])
    def reviews():
        return get_store().reviews()

    @app.post("/leads/{lead_id}/reject", dependencies=[Depends(check_key)])
    def reject(lead_id: str, reason: Reason):
        lead = get_store().lead(lead_id)
        if not reason.why.strip():
            raise NotAllowed("Add a reason first.")
        if not lead or not lead.get("draft") or sent(lead_id):
            raise NotAllowed("There's no draft waiting for this lead.")
        made = review(lead, None, reason.why, utc(datetime.now(timezone.utc)))
        # Saved before anything slow, so the draft can't be sent meanwhile. Then look again: a send may have started
        # just before. Sending does the same the other way round (outreach.py), so one of the two always notices.
        get_store().save_review(lead_id, made)
        if sent(lead_id):
            get_store().delete_review(lead_id)
            raise NotAllowed("This email is already being sent, so it can't be rejected.")
        model = state["desk"].d.model if state["desk"] else Groq(settings.groq_key, settings.groq_model, spare=settings.second_model) if settings.groq_key else None
        changes = label(made, model)
        if changes and made in get_store().reviews():  # not when it was undone while the model was thinking
            made = made | {"changes": changes}
            get_store().save_review(lead_id, made)
        return made

    @app.post("/leads/{lead_id}/draft", dependencies=[Depends(check_key)])
    def rewrite(lead_id: str):
        lead = get_store().lead(lead_id)
        if not lead or not lead.get("draft") or not lead.get("contact") or sent(lead_id) or rejected(lead_id):
            raise NotAllowed("There's no draft waiting for this lead.")
        model = get_desk().d.model
        if "research" not in lead["contact"]:  # found before we researched people, or the search failed then
            with httpx.Client() as web:
                found = research(lead, Tavily(settings.tavily_key, web) if settings.tavily_key else None, model, logging.getLogger("uvicorn.error").warning)
            if found is not None:
                lead["contact"]["research"] = found
        written = compose(lead, settings.sender_name, model, get_store().reviews())
        get_store().update_lead(lead_id, {"draft": written, "contact": lead["contact"]})
        return written

    @app.post("/leads/{lead_id}/email", dependencies=[Depends(check_key)])
    def find_email(lead_id: str, person: Name):
        lead = get_store().lead(lead_id)
        if not lead:
            raise HTTPException(404, "No such lead.")
        name = " ".join(person.name.split())
        if (lead.get("contact") or {}).get("email") or sent(lead_id):
            raise NotAllowed("This lead already has a contact.")
        if not settings.hunter_key:
            raise NotAllowed("Set HUNTER_API_KEY first, or type the address.")
        if " " not in name:
            raise NotAllowed("Add a first and a last name.")
        try:
            with contextlib.nullcontext(client) if client else httpx.Client() as web:
                found = Hunter(settings.hunter_key, web).email_of(name, lead["domain"])
        except httpx.HTTPStatusError as e:
            raise NotAllowed(f"Hunter answered {e.response.status_code}{meaning('Hunter', e.response.status_code)}.") from e
        except httpx.HTTPError as e:
            raise NotAllowed(f"Hunter didn't answer ({type(e).__name__}). Try again.") from e
        if not found:
            raise NotAllowed(f"Hunter found no address for {name} at {lead['domain']}. No credit was used.")
        return {"email": found["email"], "title": found.get("position") or "", "note": doubt(found)}

    @app.post("/leads/{lead_id}/contact", dependencies=[Depends(check_key)])
    def contact(lead_id: str, person: Person | None = None):
        lead = get_store().lead(lead_id)
        if not lead:
            raise HTTPException(404, "No such lead.")
        if (lead.get("contact") or {}).get("email") or sent(lead_id):
            raise NotAllowed("This lead already has a contact.")
        given = None
        if person:
            given = {k: " ".join(v.split()) for k, v in person.model_dump().items()}
            if not given["name"] or not given["title"] or not EMAIL.fullmatch(given["email"]):
                raise NotAllowed("Add a name, a title and a full email address.")
        elif not settings.apollo_key and not settings.hunter_key:
            raise NotAllowed("Set HUNTER_API_KEY or APOLLO_API_KEY first, or add the contact by hand.")
        model = state["desk"].d.model if state["desk"] else Groq(settings.groq_key, settings.groq_model, spare=settings.second_model) if settings.groq_key else None
        log = logging.getLogger("uvicorn.error").warning
        if client:
            return pipeline.reach(lead, settings, get_store(), client, model, log, given)
        with httpx.Client(headers={"User-Agent": settings.user_agent}, follow_redirects=True) as web:
            return pipeline.reach(lead, settings, get_store(), web, model, log, given)

    @app.delete("/leads/{lead_id}/review", dependencies=[Depends(check_key)])
    def undo(lead_id: str):
        if sent(lead_id):
            raise NotAllowed("The email was sent, so this can't be undone.")
        get_store().delete_review(lead_id)
        return {"ok": True}

    @app.post("/inbound/{token}")
    def inbound(token: str):
        """Resend calls this when a reply arrives, and Supabase every 5 minutes. It only makes us look."""
        if not any(known and hmac.compare_digest(token.encode(), known.encode()) for known in (settings.inbound_token, get_store().secret("reply_check"))):
            raise HTTPException(404)
        get_desk().check()
        return {"ok": True}

    @app.post("/leads/{lead_id}/send", dependencies=[Depends(check_key)])
    def send(lead_id: str, email: Email):
        return {"status": send_checked(lead_id, email)["status"]}

    @app.post("/outreach/check", dependencies=[Depends(check_key)])
    def check():
        return get_desk().check()

    @app.post("/outreach/{lead_id}/reply", dependencies=[Depends(check_key)])
    def reply(lead_id: str, answer: Answer):
        return {"status": get_desk().reply(lead_id, answer.text)["status"]}

    @app.post("/outreach/{lead_id}/resolve", dependencies=[Depends(check_key)])
    def resolve(lead_id: str, how: Resolution):
        return {"status": get_desk().resolve(lead_id, how.action)["status"]}

    return app
