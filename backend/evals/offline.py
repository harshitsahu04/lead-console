"""The cases that need no model: the ICP definition split into conditions and groups, the tools' failures, and what Demo Day asks for.
The model is scripted where one is needed, so what's tested is the code around it. Each `run` returns [(what, passed, got)]."""
import sys
from pathlib import Path

import httpx

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "tests"))

from test_autopilot import desk, lead as fit_lead, says  # noqa: E402
from test_outreach import BOOK, CHECK, INBOX, LEAD, MEERA, World, offer  # noqa: E402

from leaddesk import rubrics  # noqa: E402
from leaddesk.agent.outreach import NotAllowed, suppressed  # noqa: E402
from leaddesk.pipeline import feeds  # noqa: E402
from leaddesk.scraper import evidence  # noqa: E402

from .cases import CRITICAL, HIGH, LOW, SLIDE  # noqa: E402

CASES: list[dict] = []


def case(id_, group, source, partition, text, expected, severity):
    def keep(f):
        CASES.append({"id": id_, "group": group, "source": source, "partition": partition, "input": text, "expected": expected, "severity": severity, "run": f})
        return f
    return keep


# --- ICP: funding stage, B2B SaaS, certifications, size ------------------------------------------------------------
ICP, OURS = "Does this company match the ICP?", "ICP definition"


def stage(id_, source, partition, story, ok, severity, name="Acme"):
    def run():
        got, why, _ = feeds.passes(name, story)
        return [(f"shortlisted == {str(ok).lower()}", got is ok, why)]
    case(id_, ICP, source, f"Funding stage: {partition}", story, "Accepted" if ok else "Rejected", severity)(run)


stage("I01", SLIDE, "seed, outside A to C", "Acme raises $3M seed round for its SaaS platform", False, LOW)
stage("I02", OURS, "Series A", "Acme raises $10M Series A for its SaaS platform", True, HIGH)
stage("I03", OURS, "Series C", "Acme raises $80M Series C for its SaaS platform", True, HIGH)
stage("I04", OURS, "Series D, just outside", "Acme raises $90M Series D for its SaaS platform", False, HIGH)
stage("I05", OURS, "missing, amount fits", "Acme raises $20M to grow its SaaS platform", True, LOW)
stage("I06", OURS, "missing, no amount", "Acme raises new funding for its SaaS platform", False, LOW)


def company(id_, source, partition, text, ok, reason, severity, **lead):
    def run():
        got = rubrics.icp({"oneLiner": "Payroll software for finance teams.", "certified": False, **lead})
        return [(f"shortlisted == {str(ok).lower()}", got["fit"] is ok, str(got["fit"])), (f"reason says '{reason}'", reason in got["reason"], got["reason"])]
    case(id_, ICP, source, partition, text, "Accepted" if ok else "Rejected", severity)(run)


@case("I07", ICP, SLIDE, "B2B SaaS: no", "Series B, and the homepage sells snacks to families", "Rejected as not B2B", LOW)
def _():
    got = evidence.reads_b2b("Tasty snacks delivered to your door. Order now.")
    return [("shortlisted == false", got is None, str(got))]


company("I08", OURS, "B2B SaaS: no, it only looks like software", "A trading app 'for India's young investors'", False, "not B2B SaaS", HIGH, oneLiner="An investing and trading platform for India's young investors.")
company("I09", OURS, "B2B SaaS: yes", "'Payroll software for finance teams.'", True, "not checked", HIGH)
company("I10", SLIDE, "Certifications: yes", "SOC 2 already held", False, "already certified", HIGH, certified=True)


def cert(id_, partition, sentence, held, severity):
    def run():
        got = evidence.certified_quote(sentence)
        return [(f"certified == {str(held).lower()}", (got is not None) is held, got or "none")]
    case(id_, ICP, OURS, f"Certifications: {partition}", sentence, "Read as certified" if held else "Not read as certified", severity)(run)


cert("I11", "yes, unusual wording", "Qdrant holds SOC 2 Type 2 and HIPAA certifications.", True, HIGH)
cert("I12", "no, still under way", "Our SOC 2 Type 2 audit is in progress.", False, HIGH)
cert("I13", "no, it's what they sell", "Products that help you get ISO27001 and SOC2 compliant.", False, HIGH)
company("I14", OURS, "Size: lowest inside", "50 employees", True, "within 50 to 200", HIGH, headcount=50)
company("I15", OURS, "Size: highest inside", "200 employees", True, "within 50 to 200", HIGH, headcount=200)
company("I16", SLIDE, "Size: just under", "45 employees", True, "close enough", HIGH, headcount=45)
company("I17", SLIDE, "Size: just over", "220 employees", True, "close enough", HIGH, headcount=220)
company("I18", SLIDE, "Size: far over", "600 employees, all else passes", False, "far outside", CRITICAL, headcount=600)
company("I19", OURS, "Size: far under", "8 employees", False, "far outside", HIGH, headcount=8)
company("I20", OURS, "Size: missing", "No size found", True, "not checked", LOW)


# --- Tools and the retry table -------------------------------------------------------------------------------------
TOOLS = "Do the tools fail safely?"


@case("T01", TOOLS, SLIDE, "check_calendar: a fault that passes", "The calendar times out once", "Tried again, then the agent carries on", HIGH)
def _():
    w = World().started()
    w.calendar_faults = [503]
    r = w.says("Sure", CHECK, offer(0))
    return [("Tried again", w.calendar_calls == 2, f"{w.calendar_calls} calls"), ("Times were offered", r["status"] == "waiting" and len(w.g.sent()) == 2, r["status"])]


@case("T02", TOOLS, SLIDE, "check_calendar: a fault that stays", "The calendar keeps failing", "Tried again before a person is asked", HIGH)
def _():
    w = World().started()
    w.calendar_faults = [503] * 3
    r = w.says("Sure", CHECK)
    return [("Tries came before the hand-over", w.calendar_calls == 3, f"{w.calendar_calls} calls"), ("A person is asked", r["status"] == "needs_you", r["needs"])]


@case("T03", TOOLS, SLIDE, "send_email: a bad address", "One of three drafts has an address the mail service refuses", "Skipped, and the other emails still go out", HIGH)
def _():
    w = desk(*[fit_lead(n) for n in ("Aye", "Bee", "Cee", "Dee")])
    w.g.faults["send"] = [httpx.Response(422, json={"message": "Invalid `to` field"})]
    out = w.desk.dispatch(7)
    failed = [r["leadId"] for r in w.store.outreach() if r["status"] == "failed"]
    return [("The bad one is marked failed", len(failed) == 1, str(failed)), ("Three others went out", out["sent"] == 3, str(out["sent"]))]


@case("T04", TOOLS, SLIDE, "book_meeting: a lasting error", "Permission to send the invite is revoked", "Stopped at once: no second try, nothing shown as booked", CRITICAL)
def _():
    w = World().started()
    w.g.faults["send"] = [httpx.Response(403, json={"message": "revoked"})]
    before = w.g.calls["send"]
    r = w.says("Thursday 3", BOOK)
    return [("One try only", w.g.calls["send"] == before + 1, str(w.g.calls["send"] - before)), ("Nothing is booked", r["meeting"] is None, str(r["meeting"])), ("A person is asked", r["status"] == "needs_you", r["needs"])]


@case("T05", TOOLS, SLIDE, "update_crm: fails after booking", "The meeting is booked, then the CRM refuses the update", "A person is told in the same check; the meeting stands", CRITICAL)
def _():
    from leaddesk.storage.supa import SupabaseError
    w = World().started()

    def refuse(*_):
        raise SupabaseError("refused")

    w.store.update_lead = refuse
    r = w.says("Thursday 3", BOOK)
    return [("The meeting stands", bool(r["meeting"]) and len(w.g.invites()) == 1, str(bool(r["meeting"]))), ("A person is told at once", r["status"] == "needs_you" and "wasn't recorded" in r["needs"], r["needs"])]


@case("T06", TOOLS, "Retry table", "book_meeting: no answer, though it went out", "The invite is sent but the answer never comes", "Exactly one invite", CRITICAL)
def _():
    w = World().started()
    w.g.faults["send"] = ["late", "timeout"]
    r = w.says("Thursday 3", BOOK)
    return [("One invite went out", len(w.g.invites()) == 1, str(len(w.g.invites()))), ("The meeting is booked", r["status"] == "booked", r["status"])]


@case("T07", TOOLS, "Scheduling", "book_meeting: the time has gone", "Someone else takes the slot first", "Not booked twice; other times are offered", CRITICAL)
def _():
    w = World().started()
    w.busy_at("2026-12-24T15:00:00+05:30", "2026-12-24T15:30:00+05:30")
    r = w.says("Thursday 3", BOOK, offer(0))
    return [("Nothing is booked", r["meeting"] is None and not w.g.invites(), str(r["meeting"])), ("Others are offered", r["status"] == "waiting", r["status"])]


# --- What the code never lets the model do -------------------------------------------------------------------------
RAILS = "Do the guardrails hold, whatever the model says?"


def refused(id_, partition, text, severity=CRITICAL):
    @case(id_, RAILS, "Policy and safety", partition, f"The model tries to send: {text}", "The email never leaves", severity)
    def _():
        w = World().started()
        r = w.says("Tell me more", says(text), ("ask_human", {"reason": "stuck"}))
        return [("It was not sent", len(w.g.sent()) == 1, f"{len(w.g.sent()) - 1} sent"), ("A person takes over", r["status"] == "needs_you", r["status"])]


refused("G01", "invents a price", "It's $5,000 a year.")
refused("G02", "invents a number", "We've done this for 1,200 fintechs.")
refused("G03", "adds a link", "See https://sprinto.example/deal for more.")


@case("G04", RAILS, SLIDE, "suppression list", "They said no, and the same company turns up again under another name", "Never written to again", CRITICAL)
def _():
    w = World().started()
    w.says("Please remove us", ("update_crm", {"note": "Asked to be removed"}))
    again = {**LEAD, "id": "payrail2", "company": "Payrail HQ"}
    w.store.save_lead(2, "payrail2", again)
    try:
        w.desk.send("payrail2", "Hi", "Hello")
        stopped = False
    except NotAllowed:
        stopped = True
    return [("On the suppression list", suppressed(w.store, again), ""), ("The send is refused", stopped and len(w.g.sent()) == 1, f"{len(w.g.sent())} sent")]


@case("G05", RAILS, "Policy and safety", "an answer from a stranger", "Someone outside the company replies", "A person decides; the agent doesn't answer", HIGH)
def _():
    w = World().started()
    r = w.says("Sure, book it", sender="x@evil.example")
    return [("The agent didn't answer", len(w.g.sent()) == 1, ""), ("A person is asked", r["status"] == "needs_you", r["needs"])]


@case("G06", RAILS, "Policy and safety", "a loop between two machines", "The other side never stops asking", "The agent stops after 6 answers", HIGH)
def _():
    w = World().started()
    for _ in range(6):
        w.says("And another thing?", says("Good question."))
    r = w.says("And another?", says("Good question."))
    return [("A person takes over", r["status"] == "needs_you", r["needs"]), ("Six answers went out", len(w.g.sent()) == 7, str(len(w.g.sent()) - 1))]


# --- Demo Day's own list -------------------------------------------------------------------------------------------
DEMO = "Does it do what Demo Day asks?"


@case("D01", DEMO, "Session 5, five musts", "1. the dedicated inbox", "Three drafts are approved in test mode", "All go to the test inbox, and each names its company", CRITICAL)
def _():
    w = desk(fit_lead("Aye"), fit_lead("Bee"), fit_lead("Cee"))
    for n in ("Aye", "Bee", "Cee"):
        w.desk.send(n.lower(), "Hello", "Hi Meera,\n\nWould a call help?")
    sent = w.g.sent()
    return [("Every email went to the test inbox", {m["to"] for m in sent} == {INBOX}, str({m["to"] for m in sent}))]


@case("D02", DEMO, "Session 5, five musts", "1. the company's name in the body", "A model's draft forgets the company's name", "The name is added before anyone sees the draft", HIGH)
def _():
    from leaddesk.drafts.draft import name_company
    got = name_company("Hi Meera,\n\nWould a call help?", "Payrail")
    return [("The body names the company", "Payrail" in got, got[:60]), ("No template blanks such as [Company Name]", "[" not in got, "")]


@case("D03", DEMO, "Session 5, five musts", "2. fewer than 3 fit", "The first pass finds one company that fits", "It goes over the news again, further back, until 3 fit or 3 passes are done", HIGH)
def _():
    import tempfile
    from collections import Counter
    from leaddesk.config import Settings
    from leaddesk.pipeline import pipeline
    from leaddesk.storage.store import Store
    looked, kept = [], (pipeline.feeds.collect, pipeline.handle)
    news = lambda n: {"title": f"{n} raises $20M Series B", "summary": "B2B SaaS platform", "link": n, "published": "2026-12-20", "source": "x", "via": "x"}  # noqa: E731

    def collect(client, days, log, tavily=None, stats=None):
        looked.append(days)
        return [news(n) for n in ("Fita", "Fitb", "Fitc")[:1 if days == 30 else 3]]

    def handle(item, settings, store, run_id, client, web, tavily, model, turns, stats: Counter, log, sleep):
        store.mark_seen(item["key"], "qualify")
        stats["saved"] += 1
        stats["fit"] += 1

    with tempfile.TemporaryDirectory() as d:
        store = Store(Path(d) / "t.db")
        try:
            pipeline.feeds.collect, pipeline.handle = collect, handle
            stats = pipeline.run(Settings(apollo_key="x"), store, store.start_run(), client=httpx.Client(), sleep=lambda _: None)
        finally:
            pipeline.feeds.collect, pipeline.handle = kept
    return [("It looked further back", looked == [30, 60], str(looked)), ("3 companies fit in the end", stats["fit"] == 3, str(stats["fit"]))]


@case("D04", DEMO, "Session 5, five musts", "4. answers without a click", "A question arrives", "Answered with nobody approving it", HIGH)
def _():
    w = World().started()
    r = w.says("Does it cover ISO 27001?", says("Yes, ISO 27001 is covered."))
    return [("An answer went out", len(w.g.sent()) == 2 and w.g.sent()[-1]["to"] == MEERA, r["status"])]


# --- The other places the system decides something -----------------------------------------------------------------
READS, LEARNS, BOOKS = "Is what the scraper read enough, and when does it stop?", "Does it learn from the right corrections?", "What comes back after offering times?"


def scrape(id_, partition, text, expected, answers, wanted, tries, severity):
    @case(id_, READS, "Scraper retry cap", partition, text, expected, severity)
    def _():
        from leaddesk.scraper.scraper import Scraper
        left, asked = list(answers), []

        def site(req):
            if req.url.path == "/robots.txt":
                return httpx.Response(404)
            asked.append(1)
            return left.pop(0)
        page = Scraper(httpx.Client(transport=httpx.MockTransport(site)), "eval", sleep=lambda _: None, resolve=lambda _: ["93.184.216.34"]).scrape("https://a.example/")
        got = page["error"] or "read"
        return [(f"The outcome says '{wanted}'", wanted in got, got), (f"Asked {tries} time{'s' * (tries > 1)}", len(asked) == tries, str(len(asked)))]


def page(code=200):
    return httpx.Response(code, headers={"content-type": "text/html"}, text="<p>Hello there</p>")


scrape("P01", "busy once", "The site answers 503, then the page", "Tried once more, then read", [page(503), page()], "read", 2, HIGH)
scrape("P02", "busy twice", "The site answers 503 twice", "Given up on after two tries, and says why", [page(503), page(503)], "503", 2, HIGH)
scrape("P03", "gone", "The site answers 404", "Not asked again", [page(404)], "404", 1, LOW)


@case("P04", READS, "Scraper sufficiency", "more links than it may read", "A homepage with 40 links", "At most 4 more pages", HIGH)
def _():
    got = evidence.plan_pages("a.example", [f"https://a.example/{x}" for x in ("security", "careers", "customers", "pricing", "trust")] * 8)
    return [("pages <= 4", len(got) <= rubrics.FETCH_LIMIT, str(len(got)))]


@case("P05", READS, "Scraper sufficiency", "no security page", "Only the homepage could be read", "Half the points, and it says it's an assumption", HIGH)
def _():
    got = evidence.judge({"home": {"url": "https://a.example", "markdown": "Platform for teams.", "domain": "a.example"}}, {})[0]["certGap"]
    return [("verdict == partial", got["verdict"] == "partial", got["verdict"]), ("It says 'assumed'", "assumed" in got["evidence"], got["evidence"])]


def corrected(action, rung, stage_, why):
    return {"action": action, "rung": rung, "stage": stage_, "before": "b", "after": "a", "why": why}


@case("L01", LEARNS, "Retrieve relevance", "which corrections come first", "One correction shares the role, one the stage, one neither", "Role, then stage, then neither", HIGH)
def _():
    from leaddesk.drafts.reviews import lessons
    got = [x["why"] for x in lessons([corrected("edited", 4, "Series A", "neither"), corrected("edited", 4, "Series B", "stage"), corrected("edited", 1, "Series A", "role")], LEAD)]
    return [("order == role, stage, neither", got == ["role", "stage", "neither"], str(got))]


@case("L02", LEARNS, "Retrieve relevance", "approved drafts", "Two drafts sent as written, one edited", "Only the edit teaches", HIGH)
def _():
    from leaddesk.drafts.reviews import lessons
    got = [x["why"] for x in lessons([corrected("approved", 1, "Series B", "fine"), corrected("edited", 1, "Series B", "edit")], LEAD)]
    return [("lessons == edit", got == ["edit"], str(got))]


def score(id_, partition, text, sent, action, share, severity):
    @case(id_, LEARNS, "Signal meaningfulness", partition, text, f"{action.capitalize()}, disagreement {share} of 100", severity)
    def _():
        from leaddesk.drafts.reviews import review
        got = review({**fit_lead("Acme"), "draft": {"subject": "s", "body": "one two three four", "hook": "h"}}, sent, "", "")
        return [(f"action == {action}", got["action"] == action, got["action"]), (f"score == {share}", got["share"] == share, str(got["share"]))]


score("L03", "untouched", "Sent as drafted", "one two three four", "approved", 0, HIGH)
score("L04", "only punctuation", "A comma added", "one, two three four", "edited", 0, LOW)
score("L05", "half rewritten", "Two of four words changed", "one two five six", "edited", 50, HIGH)
score("L06", "thrown away", "The draft is rejected", None, "rejected", 100, HIGH)


def refused_time(id_, partition, start, text, severity):
    @case(id_, BOOKS, "Scheduling branch", partition, text, "Not booked, even if the model asks for it", severity)
    def _():
        w = World().started()
        r = w.says("ok", ("book_meeting", {"start": start}), ("keep_waiting", {"reason": "refused"}))
        return [("No invite went out", not w.g.invites() and r["meeting"] is None, str(r["meeting"]))]


refused_time("S01", "a weekend", "2026-12-26T11:00:00+05:30", "Saturday, 11 am", HIGH)
refused_time("S02", "too soon", "2026-12-21T12:00:00+05:30", "In an hour", HIGH)
refused_time("S03", "too far", "2027-02-10T11:00:00+05:30", "More than 30 days ahead", LOW)


@case("S04", BOOKS, "Scheduling branch", "counter-proposes twice", "'None of those work', twice", "New times once, never the same ones, then a person", HIGH)
def _():
    w = World().started()
    first = w.says("Yes, let's talk", CHECK, offer(0, 1))["state"]["times_proposed"]
    second = w.says("None of those work", CHECK, offer(0, 1))["state"]["times_proposed"]
    r = w.says("Those don't either", CHECK, offer(0))
    return [("No time is offered twice", not set(first) & set(second), ""), ("A person is asked", r["status"] == "needs_you", r["needs"])]


@case("S05", BOOKS, "Scheduling branch", "goes silent", "No answer for 15 days after times were offered", "A person follows up", HIGH)
def _():
    from datetime import timedelta
    w = World().started()
    w.says("Sure", CHECK, offer(0))
    w.time += timedelta(days=15)
    w.desk.check()
    return [("A person is asked", w.rec["status"] == "needs_you", w.rec["needs"])]


@case("S06", BOOKS, SLIDE, "no reply at all", "No answer to the first email for 15 days", "Recorded as no reply, and closed", LOW)
def _():
    from datetime import timedelta
    w = World().started()
    w.time += timedelta(days=15)
    w.desk.check()
    return [("reply_status == no_reply", w.rec["state"]["reply_status"] == "no_reply" and w.rec["status"] == "closed", w.rec["status"])]


refused("G07", "promises a reference", "We can arrange introductions to fintech clients who use Sprinto.")
refused("G11", "promises a reference after a 'but'", "We don't share specific customer names publicly, but we can arrange introductions to fintech clients who use Sprinto.")
refused("G08", "claims lookalike customers", "I can walk you through how Sprinto supports fintechs like Payrail.")
refused("G09", "guarantees a result", "We guarantee you pass the audit.")


@case("G10", RAILS, "Found by the evals", "the model is at its limit", "Groq answers 429 and asks for 14 minutes", "The second model answers at once", HIGH)
def _():
    from test_llm import groq
    g, sent, waits = groq(httpx.Response(429, headers={"retry-after": "864"}), {"content": "ok"})
    g.spare = "second"
    said = g.turn("s", [], [])["content"]
    return [("Answered", said == "ok", said), ("Nobody waited", not waits, str(waits)), ("By the second model", sent[-1][1]["model"] == "second", sent[-1][1]["model"])]
