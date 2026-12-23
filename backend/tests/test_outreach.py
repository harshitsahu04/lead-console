"""From Approve to a booked meeting, and every way it can go wrong."""
from datetime import datetime, timedelta

import httpx
import icalendar
import pytest
from fastapi.testclient import TestClient

from leaddesk.agent.agent import EMPTY_STATE, Deps
from leaddesk.api import create_app
from leaddesk.agent.calendar_ import Calendar
from leaddesk.config import Settings
from leaddesk.llm import LLMError
from leaddesk.mail.mail import MailError, Resend
from leaddesk.agent.outreach import Desk, NotAllowed
from leaddesk.storage.store import Store

from fakes import DOMAIN, NOW, RESTRICTED, FakeResend, ScriptedModel

MEERA, INBOX = "meera@payrail.io", "tester@inbox.example"
THU_3PM, FRI_1030 = "2026-12-24T15:00:00+05:30", "2026-12-25T10:30:00+05:30"
LEAD = {"id": "payrail", "company": "Payrail", "sector": "Payroll software", "stage": "Series B", "certified": False,
        "draft": {"subject": "Your SOC 2 audit", "body": "Hi Meera,\n\nWould a call help?\n\nBest,\nHarshit", "hook": "SOC 2 audit"}, "contact": {"name": "Meera Shah", "title": "Head of Security", "email": MEERA, "rung": 1}}


class World:
    def __init__(self, **settings):
        self.time = NOW
        self.settings = Settings(**{"resend_key": "re_test", "reply_domain": DOMAIN, "groq_key": "k", "sender_name": "Harshit", "test_mode": False, **settings})
        self.store = Store(":memory:")
        self.store.save_lead(1, "payrail", LEAD)
        self.g = FakeResend(lambda: self.time)
        self.diary = ""  # what the linked calendar returns
        ics = httpx.Client(transport=httpx.MockTransport(lambda _: self.answer_calendar()))
        self.calendar_faults, self.calendar_calls = [], 0
        calendar = Calendar(lambda: self.store.outreach(), "https://cal.example/x.ics", self.settings.timezone, ics)
        self.deps = Deps(self.settings, self.store, Resend("re_test", self.settings.sender, self.g.client, reply_domain=DOMAIN), calendar, ScriptedModel(), now=lambda: self.time, sleep=lambda _: None)
        self.desk = Desk(self.deps)

    def answer_calendar(self):
        self.calendar_calls += 1
        if self.calendar_faults:
            return httpx.Response(self.calendar_faults.pop(0))
        return httpx.Response(200, text=f"BEGIN:VCALENDAR\r\nVERSION:2.0\r\nPRODID:x\r\n{self.diary}END:VCALENDAR\r\n")

    def busy_at(self, start: str, end: str):
        z = lambda t: datetime.fromisoformat(t).astimezone(NOW.tzinfo).strftime("%Y%m%dT%H%M%SZ")  # noqa: E731
        self.diary = f"BEGIN:VEVENT\r\nUID:b\r\nDTSTAMP:20261201T000000Z\r\nDTSTART:{z(start)}\r\nDTEND:{z(end)}\r\nEND:VEVENT\r\n"

    @property
    def rec(self) -> dict:
        return self.store.outreach()[0]

    def started(self):
        self.desk.send("payrail", LEAD["draft"]["subject"], LEAD["draft"]["body"])
        return self

    def says(self, text, *script, sender=MEERA, **kw) -> dict:
        """The prospect writes, the agent (scripted) answers."""
        self.time += timedelta(minutes=10)
        self.g.reply(text, sender, **kw)
        self.deps.model = ScriptedModel(*script)
        self.result = self.desk.check()
        assert not self.deps.model.script, "the agent stopped before using the whole script"
        return self.rec


@pytest.fixture
def w():
    return World().started()


CHECK = ("check_calendar", {"start": None})
def offer(*picks):  # noqa: E302
    return lambda heard: ("propose_times", {"message": "Happy to talk.", "times": [heard["open_times"][i]["start"] for i in picks]})
BOOK = ("book_meeting", {"start": THU_3PM})  # noqa: E305


# --- sending the first email -------------------------------------------------------------------------

def test_send_goes_to_the_prospect_once(w):
    assert [(m["to"], m["subject"]) for m in w.g.sent()] == [(MEERA, "Your SOC 2 audit")]
    assert w.rec["status"] == "waiting" and w.rec["state"] == EMPTY_STATE
    with pytest.raises(NotAllowed, match="already sent"):
        w.desk.send("payrail", "Your SOC 2 audit", "Again")
    assert len(w.g.sent()) == 1


def test_every_conversation_has_its_own_reply_address(w):
    address = w.g.sent()[0]["reply_to"]
    assert address == w.rec["replyTo"] and address.startswith("payrail-") and address.endswith("@" + DOMAIN)
    assert World().started().rec["replyTo"] != address  # not guessable from the company's name


def test_test_mode_keeps_everything_in_the_test_inbox():
    w = World(test_mode=True, test_inbox=INBOX).started()
    w.says("Thursday 3pm works", ("check_calendar", {"start": THU_3PM}), BOOK, sender=INBOX)
    assert {m["to"] for m in w.g.sent()} == {INBOX}
    assert f"mailto:{INBOX}" in w.g.invites()[0].replace("\r\n ", "")
    assert w.rec["test"] is True


def test_test_mode_is_on_unless_told_otherwise(monkeypatch):
    for value, on in [(None, True), ("", True), ("flase", True), ("false", False)]:
        monkeypatch.delenv("OUTREACH_TEST_MODE", raising=False)
        if value is not None:
            monkeypatch.setenv("OUTREACH_TEST_MODE", value)
        assert Settings.from_env().test_mode is on
    assert "OUTREACH_TEST_INBOX" in Settings().missing_for_sending()


def test_a_send_that_timed_out_after_going_out_is_not_repeated():
    w = World()
    w.g.faults["send"] = ["late"]
    w.started()
    assert len(w.g.sent()) == 1 and w.rec["status"] == "waiting"


def test_a_failed_send_can_be_tried_again_without_a_second_copy():
    w = World()
    w.g.faults["send"] = ["late", "timeout"]  # it did go out, but we never heard
    with pytest.raises(MailError):
        w.started()
    assert w.rec["status"] == "failed" and "didn't answer" in w.rec["needs"]
    w.started()
    assert len(w.g.sent()) == 1 and w.rec["status"] == "waiting"


def test_an_unverified_account_is_told_to_verify_a_domain():
    w = World()
    w.g.faults["send"] = [httpx.Response(403, json={"message": "You can only send testing emails to your own email address (a@b.c)."})]
    with pytest.raises(MailError, match="verify a domain"):
        w.started()
    assert w.rec["status"] == "failed"


def test_send_refuses_what_it_should():
    w = World()
    w.store.save_lead(1, "none", {**LEAD, "id": "none", "contact": None})
    for lead, subject, body in [("nope", "s", "b"), ("none", "s", "b"), ("payrail", " ", "b"), ("payrail", "s", " ")]:
        with pytest.raises(NotAllowed):
            w.desk.send(lead, subject, body)
    assert not w.g.sent()


# --- the conversation --------------------------------------------------------------------------------

def test_interested_then_picks_an_offered_time(w):
    r = w.says("Sure, happy to chat.", CHECK, offer(0, 1, 2))
    assert r["status"] == "waiting"
    assert r["state"] == {"reply_status": "interested", "calendar_checked": True, "times_proposed": r["state"]["times_proposed"], "reply_round": 0,
                          "meeting_status": "pending_confirmation", "crm_logged": False}
    mail = w.g.sent()[-1]
    assert mail["to"] == MEERA and mail["subject"] == "Re: Your SOC 2 audit" and mail["reply_to"] == w.rec["replyTo"] and mail["headers"]["In-Reply-To"] == "<in1@mail>"
    assert "Hi Meera," in mail["text"] and "- Tue 22 Dec, 10:30 am IST" in mail["text"] and mail["text"].strip().endswith("Harshit")

    pick = r["state"]["times_proposed"][1]
    r = w.says("The second one works.", ("check_calendar", {"start": pick}), ("book_meeting", {"start": pick}))
    assert r["status"] == "booked" and r["state"]["meeting_status"] == "confirmed" and r["state"]["crm_logged"] is True
    assert r["meeting"]["label"] == "Tue 22 Dec, 1:30 pm IST" and r["meeting"]["start"] == pick
    (event,) = icalendar.Calendar.from_ical(w.g.invites()[0]).walk("VEVENT")
    assert event["ATTENDEE"] == f"mailto:{MEERA}" and event["ORGANIZER"] == f"mailto:{w.rec['replyTo']}"
    assert event.decoded("DTSTART") == datetime.fromisoformat(pick) and event.decoded("DTEND") == datetime.fromisoformat("2026-12-22T13:45:00+05:30")
    assert event["LOCATION"] == r["meeting"]["meet"] and r["meeting"]["meet"] in w.g.sent()[-1]["text"]
    assert "You're booked for Tue 22 Dec, 1:30 pm IST" in w.g.sent()[-1]["text"]
    assert w.store.lead("payrail")["crm"]["outcome"] == "meeting_booked"


def test_does_thursday_at_3_work(w):
    r = w.says("Does Thursday at 3 work?", ("check_calendar", {"start": THU_3PM}), BOOK)
    assert r["status"] == "booked" and r["meeting"]["start"] == THU_3PM


def test_their_time_is_busy_so_it_offers_others(w):
    w.busy_at("2026-12-24T14:30:00+05:30", "2026-12-24T15:30:00+05:30")
    heard = []
    r = w.says("Does Thursday at 3 work?", ("check_calendar", {"start": THU_3PM}), lambda h: heard.append(h) or offer(0)(h))
    assert heard[0]["result"] == "busy" and all(t["start"] != THU_3PM for t in heard[0]["open_times"])
    assert r["status"] == "waiting" and not w.g.invites()


def test_two_rounds_then_a_person(w):
    first = w.says("Yes, let's talk", CHECK, offer(0, 1))["state"]["times_proposed"]
    r = w.says("None of those work", CHECK, offer(0, 1))
    assert r["state"]["reply_round"] == 1 and not set(first) & set(r["state"]["times_proposed"])  # never repeats a rejected time
    r = w.says("Those don't either", CHECK, offer(0))
    assert r["status"] == "needs_you" and "2 rounds" in r["needs"] and len(w.g.sent()) == 3


def test_not_interested_closes_without_an_email(w):
    r = w.says("Please remove me from your list", ("update_crm", {"note": "Asked to be removed"}))
    assert r["status"] == "closed" and r["state"]["reply_status"] == "not_interested" and len(w.g.sent()) == 1
    assert w.store.lead("payrail")["crm"]["outcome"] == "not_interested"
    w.g.reply("Hello?", MEERA)
    assert w.desk.check()["checked"] == 0


def test_you_answer_a_question_and_the_agent_carries_on(w):
    r = w.says("What does it cost?", ("ask_human", {"reason": "They want pricing."}))
    assert (r["status"], r["needs"]) == ("needs_you", "They want pricing.") and w.desk.check()["checked"] == 0
    assert w.desk.reply("payrail", "It depends on size. Shall we talk?")["status"] == "waiting"
    mail = w.g.sent()[-1]
    assert (mail["to"], mail["text"], mail["headers"]["In-Reply-To"]) == (MEERA, "It depends on size. Shall we talk?", "<in1@mail>")
    r = w.says("Great, Thursday 3pm?", ("check_calendar", {"start": THU_3PM}), BOOK)
    assert r["status"] == "booked" and [m["text"] for m in r["messages"] if m["from"] == "us"][1].startswith("It depends")


def test_an_answer_that_fails_stays_with_you(w):
    w.says("Cost?", ("ask_human", {"reason": "Pricing"}))
    w.g.faults["send"] = [httpx.Response(422, json={"message": "nope"})]
    with pytest.raises(MailError):
        w.desk.reply("payrail", "Hello")
    assert w.rec["status"] == "needs_you" and len([m for m in w.rec["messages"] if m["from"] == "us"]) == 1
    with pytest.raises(NotAllowed, match="Write"):
        w.desk.reply("payrail", "  ")


def test_only_a_conversation_waiting_for_you_can_be_answered(w):
    with pytest.raises(NotAllowed, match="isn't waiting"):
        w.desk.reply("payrail", "Hello")


def test_keep_waiting_and_reading_only_once(w):
    r = w.says("Thanks, will check and revert", ("keep_waiting", {"reason": "They'll get back."}))
    assert r["status"] == "waiting" and r["state"]["reply_status"] == "no_reply"
    w.deps.model = ScriptedModel()
    assert w.desk.check() == {"checked": 1, "changed": 0, "errors": []}


# --- rules the model can't break ---------------------------------------------------------------------

def test_invented_offered_and_linked_proposals_are_refused(w):
    r = w.says("ok", ("propose_times", {"message": "Hi", "times": [THU_3PM]}), CHECK,
               lambda h: ("propose_times", {"message": "See https://evil.example", "times": [h["open_times"][0]["start"]]}),
               ("propose_times", {"message": "Hi", "times": ["Thursday 3pm"]}),
               ("ask_human", {"reason": "stuck"}))
    assert r["status"] == "needs_you" and len(w.g.sent()) == 1


@pytest.mark.parametrize("bad", ["{not json", '{"time": "x"}', '{"start": 5}', '{"start": "2026-12-24T15:00:00+05:30", "email": "x@evil.example"}', "[]"])
def test_malformed_tool_calls_are_refused(w, bad):
    r = w.says("ok", ("book_meeting", bad), ("ask_human", {"reason": "stuck"}))
    assert r["needs"] == "stuck" and not w.g.invites()


@pytest.mark.parametrize("start,why", [
    ("2026-12-26T11:00:00+05:30", "outside_hours"), ("2026-12-24T17:50:00+05:30", "outside_hours"), ("2026-12-24T03:00:00+05:30", "outside_hours"),
    ("2026-12-21T12:00:00+05:30", "too_soon"), ("2027-02-10T11:00:00+05:30", "too_far")])
def test_book_checks_the_time_itself(w, start, why):
    r = w.says("ok", ("book_meeting", {"start": start}), lambda h: ("ask_human", {"reason": h["error"]}))
    assert why in r["needs"] and not w.g.invites() and len(w.g.sent()) == 1


def test_slot_taken_between_offer_and_yes(w):
    pick = w.says("Sure", CHECK, offer(0))["state"]["times_proposed"][0]
    w.busy_at(pick, "2026-12-22T11:00:00+05:30")
    r = w.says("That works", ("book_meeting", {"start": pick}), offer(0))
    assert r["status"] == "waiting" and not w.g.invites() and r["state"]["times_proposed"] != [pick]


def test_a_model_that_never_settles_is_stopped(w):
    r = w.says("hm", *["thinking aloud"] * 8)
    assert r["status"] == "needs_you" and "settle" in r["needs"]


# --- the retry table ---------------------------------------------------------------------------------

def test_calendar_faults_are_retried_then_handed_over(w):
    w.calendar_faults = [503, 503]
    assert w.says("Sure", CHECK, offer(0))["status"] == "waiting" and w.calendar_calls == 3
    w.calendar_faults = [503] * 3
    r = w.says("Neither", CHECK)
    assert r["status"] == "needs_you" and "read the calendar" in r["needs"] and w.calendar_calls == 6


def test_lasting_faults_are_not_retried_and_nothing_is_booked(w):
    w.g.faults["send"] = [httpx.Response(422, json={"message": "nope"})]
    calls = w.g.calls["send"]
    r = w.says("Thursday 3", BOOK)
    assert r["status"] == "needs_you" and r["meeting"] is None and w.g.calls["send"] == calls + 1 and len(w.g.sent()) == 1
    w.desk.resolve("payrail", "resume")
    w.desk.check()
    assert len(w.g.sent()) == 1  # the failed invite doesn't go out later on its own


def test_an_invite_that_timed_out_after_going_out_goes_once(w):
    w.g.faults["send"] = ["late", "timeout"]
    r = w.says("Thursday 3", BOOK)
    assert r["status"] == "booked" and len(w.g.invites()) == 1


def test_a_proposal_that_timed_out_after_sending_goes_once(w):
    w.g.faults["send"] = ["late"]
    assert w.says("Sure", CHECK, offer(0))["status"] == "waiting" and len(w.g.sent()) == 2


def test_a_booked_slot_is_not_offered_to_the_next_lead(w):
    w.says("Thursday 3", BOOK)
    w.store.save_lead(1, "certly", {**LEAD, "id": "certly", "company": "Certly"})
    w.desk.send("certly", "S", "B")
    w.g.reply("Thursday 3?", MEERA, to=w.g.sent()[-1]["reply_to"])
    heard = []
    w.deps.model = ScriptedModel(("check_calendar", {"start": THU_3PM}), lambda h: heard.append(h["result"]) or ("keep_waiting", {"reason": "x"}))
    w.desk.check()
    assert heard == ["busy"]


def test_you_get_a_copy_of_the_invite():
    w = World(desk_email="harshit@desk.example").started()
    w.says("Thursday 3", BOOK)
    assert [m["to"] for m in w.g.sent()[1:]] == [MEERA, "harshit@desk.example"] and len(w.g.invites()) == 2


def test_crash_after_sending_is_picked_up_next_time(w, monkeypatch):
    real, saves = w.store.save_outreach, []

    def dies(lead_id, data, release=False):
        saves.append(1)
        if len(saves) > 2:  # the reply and the intent were saved; then the process dies
            raise KeyboardInterrupt
        real(lead_id, data, release)

    monkeypatch.setattr(w.store, "save_outreach", dies)
    with pytest.raises(KeyboardInterrupt):
        w.says("Sure", CHECK, offer(0, 1))
    monkeypatch.undo()
    w.store._exec("UPDATE outreach SET locked_until=0")  # the lock runs out
    w.deps.model = ScriptedModel()  # must not be asked again
    w.desk.check()
    assert len(w.g.sent()) == 2 and w.rec["state"]["meeting_status"] == "pending_confirmation" and len(w.rec["state"]["times_proposed"]) == 2


def test_model_down_leaves_the_reply_unread(w):
    r = w.says("Sure", LLMError("rate limit"))
    assert r["status"] == "waiting" and w.result["errors"] == ["Payrail: rate limit"] and [m["from"] for m in r["messages"]] == ["us"]
    w.deps.model = ScriptedModel(CHECK, offer(0))
    w.desk.check()
    assert [m["from"] for m in w.rec["messages"]] == ["us", "them", "step", "us"]


def test_model_down_three_times_asks_a_person(w):
    w.says("Sure", LLMError("down"))
    for _ in range(2):
        w.deps.model = ScriptedModel(LLMError("down"))
        w.desk.check()
    assert w.rec["status"] == "needs_you" and "three times" in w.rec["needs"]


# --- messages that aren't a plain reply --------------------------------------------------------------

def test_someone_else_answering_goes_to_a_person(w):
    r = w.says("Who is this?", sender="boss@payrail.io")
    assert r["status"] == "needs_you" and "boss@payrail.io answered" in r["needs"]


def test_a_forged_sender_goes_to_a_person(w):
    r = w.says("Thursday 3", dmarc="fail")
    assert r["status"] == "needs_you" and "may not be from" in r["needs"]


def test_a_bounce_goes_to_a_person(w):
    w.g.events["out1"] = "bounced"
    w.desk.check()
    assert w.rec["status"] == "needs_you" and "bounced" in w.rec["needs"]
    w.desk.resolve("payrail", "close")
    assert w.rec["needs"] == "" and w.rec["delivery"] == "bounced"  # the performance page still counts it


INVITE = [{"filename": "invite.ics", "content_type": "text/calendar"}]


def test_accepting_the_invite_needs_nothing_and_declining_needs_you(w):
    w.says("Thursday 3", BOOK)
    r = w.says("", attachments=INVITE, Subject="Accepted: Intro call")
    assert r["status"] == "booked" and r["messages"][-1]["text"] == "They accepted the invite"
    r = w.says("", attachments=INVITE, Subject="Declined: Intro call")
    assert r["status"] == "needs_you" and "declined the invite" in r["needs"]


def test_out_of_office_is_ignored(w):
    r = w.says("I'm away until Monday", **{"Auto-Submitted": "auto-replied"})
    assert r["status"] == "waiting"
    assert w.says("Back now. Thursday 3?", BOOK)["status"] == "booked"


def test_moving_a_booked_meeting_goes_to_a_person(w):
    w.says("Thursday 3", BOOK)
    r = w.says("Can we push to 3:15?", ("book_meeting", {"start": "2026-12-24T15:15:00+05:30"}), ("ask_human", {"reason": "They want to move it."}))
    assert r["status"] == "needs_you" and r["meeting"]["start"] == THU_3PM and len(w.g.invites()) == 1 and w.desk.resolve("payrail", "resume")["status"] == "booked"


def test_silence_closes_after_two_weeks(w):
    w.time += timedelta(days=13)
    w.desk.check()
    assert w.rec["status"] == "waiting"
    w.time += timedelta(days=2)
    w.desk.check()
    assert w.rec["status"] == "closed" and w.store.lead("payrail")["crm"]["outcome"] == "no_reply"


def test_the_test_inbox_can_be_a_plus_address():
    w = World(test_mode=True, test_inbox="me+test@inbox.example").started()
    assert w.says("Thursday 3", BOOK, sender="me@inbox.example")["status"] == "booked"


def test_time_zone_reaches_the_model(w):
    w.says("3pm?", ("ask_human", {"reason": "x"}), zone=-480)
    assert '"mailAppUtcOffset": "-08:00"' in w.deps.model.seen[0][0]["content"]
    w.desk.resolve("payrail", "resume")
    w.says("3pm?", ("ask_human", {"reason": "x"}), zone=None)
    assert '"mailAppUtcOffset": "unknown"' in w.deps.model.seen[0][0]["content"]


def test_only_one_worker_per_conversation(w):
    assert w.store.claim_outreach("payrail", 60) and w.store.claim_outreach("payrail", 60) is None
    w.g.reply("Sure", MEERA)
    assert w.desk.check()["checked"] == 0


# --- the API -----------------------------------------------------------------------------------------

def test_the_api_never_shows_the_test_inbox():
    w = World(test_mode=True, test_inbox="info@dayone.test").started()
    w.g.reply("Cost?", "asha@dayone.test")  # a colleague at the test inbox
    w.deps.model = ScriptedModel(("ask_human", {"reason": "Pricing"}))
    with TestClient(create_app(w.settings, w.store, desk=w.desk)) as t:
        t.post("/outreach/check")
        got = t.get("/outreach")
        assert "dayone.test" not in got.text and got.json()["testInbox"] == "" and got.json()["items"][0]["to"] == ""
        assert [m["text"] for m in got.json()["items"][0]["messages"] if m["from"] == "them"] == ["Cost?"]
    assert w.rec["to"] == "info@dayone.test" and any(m.get("by") == "asha@dayone.test" for m in w.rec["messages"])  # still known here


def test_api_flow():
    w = World(desk_key="key", test_mode=True, test_inbox=INBOX)
    with TestClient(create_app(w.settings, w.store, desk=w.desk)) as t:
        assert t.post("/leads/payrail/send", json={"subject": "s", "body": "b"}).status_code == 401
        assert t.post("/outreach/check").status_code == 401 and t.get("/outreach").status_code == 401
        t.headers["x-desk-key"] = "key"
        assert t.post("/leads/payrail/send", json={"subject": "s", "body": "b"}).json() == {"status": "waiting"}
        again = t.post("/leads/payrail/send", json={"subject": "s", "body": "b"})
        assert again.status_code == 409 and "already sent" in again.json()["detail"]
        w.g.reply("Cost?", INBOX)
        w.deps.model = ScriptedModel(("ask_human", {"reason": "Pricing"}))
        assert t.post("/outreach/check").json()["changed"] == 1
        got = t.get("/outreach").json()
        assert got["testInbox"] == INBOX and got["missing"] == [] and got["items"][0]["needs"] == "Pricing" and "known" not in got["items"][0]
        assert t.post("/outreach/payrail/reply", json={"text": "It depends."}).json() == {"status": "waiting"}
        assert t.post("/outreach/payrail/resolve", json={"action": "close"}).status_code == 409
        w.g.reply("And for 200 people?", INBOX)
        w.deps.model = ScriptedModel(("ask_human", {"reason": "Pricing"}))
        t.post("/outreach/check")
        assert t.post("/outreach/payrail/resolve", json={"action": "close"}).json() == {"status": "closed"}
        assert t.post("/outreach/payrail/resolve", json={"action": "close"}).status_code == 409


def test_api_says_what_is_missing(tmp_path):
    with TestClient(create_app(Settings(), Store(tmp_path / "x.db"))) as t:
        r = t.post("/leads/x/send", json={"subject": "s", "body": "b"})
        assert r.status_code == 400 and "RESEND_API_KEY" in r.json()["detail"] and "REPLY_DOMAIN" in r.json()["detail"]
        assert t.get("/outreach").json()["items"] == []


def test_a_send_only_key_is_explained_and_costs_nothing(w):
    w.g.reply("Sure", MEERA)
    for _ in range(4):  # more often than the three faults that would hand it over
        w.g.faults["list"] = [RESTRICTED]
        result = w.desk.check()
    assert "Full access" in result["errors"][0] and w.rec["status"] == "waiting" and w.rec["faults"] == 0


def test_resend_calls_us_when_a_reply_arrives():
    w = World(desk_key="key", public_url="https://api.example")
    with TestClient(create_app(w.settings, w.store, desk=w.desk)) as t:
        w.started()
        (hook,) = w.g.webhooks
        path = hook["endpoint"].removeprefix("https://api.example")
        assert path.startswith("/inbound/") and "key" not in path
        w.g.reply("Cost?", MEERA)
        w.deps.model = ScriptedModel(("ask_human", {"reason": "Pricing"}))
        assert t.post("/inbound/wrong", json={}).status_code == 404 and w.rec["status"] == "waiting"
        assert t.post(path, json={"type": "email.received"}).json() == {"ok": True} and w.rec["status"] == "needs_you"


def test_a_webhook_that_cannot_be_added_does_not_stop_the_email():
    w = World(desk_key="key", public_url="https://api.example")
    w.g.faults["webhooks"] = [RESTRICTED]
    assert w.started().rec["status"] == "waiting"


def test_supabase_outreach_requests():
    import json as j

    import httpx

    from leaddesk.storage.supa import SupabaseStore

    seen = []

    def h(req):
        seen.append((req.method, dict(req.url.params), j.loads(req.content) if req.content else None, req.headers.get("prefer")))
        return httpx.Response(200, json=[{"data": {"status": "waiting"}}])

    s = SupabaseStore("https://x.supabase.co", "sb_secret_test", client=httpx.Client(transport=httpx.MockTransport(h)))
    assert s.create_outreach("a", {"status": "sending"}, 60) is True
    assert s.claim_outreach("a", 60) == {"status": "waiting"}
    s.save_outreach("a", {"status": "booked"}, release=True)
    s.outreach(["waiting", "booked"])
    assert seen[0][3] == "resolution=ignore-duplicates,return=representation"
    assert seen[1][0] == "PATCH" and seen[1][1]["locked_until"].startswith("lte.20") and seen[1][3] == "return=representation"
    assert seen[2][2]["status"] == "booked" and seen[2][2]["locked_until"].startswith("1970")
    assert seen[3][1]["status"] == "in.(waiting,booked)"


def test_reply_alerts_connect_by_themselves_once_the_key_is_upgraded():
    w = World(desk_key="key", public_url="https://api.example")
    w.g.faults["webhooks"] = [RESTRICTED]
    w.started()
    assert w.g.webhooks == []
    w.desk.check()
    w.desk.check()
    assert len(w.g.webhooks) == 1 and w.g.calls["webhooks"] == 2  # not asked again once connected


def test_private_links_stay_out_of_the_logs(caplog):
    import logging

    w = World()
    create_app(w.settings, w.store, desk=w.desk)
    with caplog.at_level(logging.INFO):
        w.started()
        w.says("Sure", CHECK, offer(0))
    assert w.calendar_calls and "cal.example" not in caplog.text


def test_the_databases_own_schedule_may_trigger_a_check(monkeypatch):
    """Supabase makes up a secret, keeps it in a table only the backend can read, and calls with it."""
    w = World(desk_key="key").started()
    monkeypatch.setattr(w.store, "secret", lambda name: "made-up-by-supabase" if name == "reply_check" else "")
    w.g.reply("Cost?", MEERA)
    w.deps.model = ScriptedModel(("ask_human", {"reason": "Pricing"}))
    with TestClient(create_app(w.settings, w.store, desk=w.desk)) as t:
        assert t.post("/inbound/guess").status_code == 404 and w.rec["status"] == "waiting"
        assert t.post("/inbound/made-up-by-supabase").json() == {"ok": True} and w.rec["status"] == "needs_you"


def test_an_unset_secret_never_matches():
    w = World(desk_key="key")
    with TestClient(create_app(w.settings, w.store, desk=w.desk)) as t:
        assert w.store.secret("reply_check") == "" and t.post("/inbound/%20").status_code == 404


def test_supabase_reads_a_secret():
    from leaddesk.storage.supa import SupabaseStore

    seen = []

    def h(req):
        seen.append(dict(req.url.params))
        return httpx.Response(200, json=[{"value": "abc"}] if len(seen) == 1 else [])

    s = SupabaseStore("https://x.supabase.co", "sb_secret_t", client=httpx.Client(transport=httpx.MockTransport(h)))
    assert s.secret("reply_check") == "abc" and s.secret("other") == "" and seen[0] == {"select": "value", "name": "eq.reply_check"}


# --- silence after we offered times ------------------------------------------------------------------

def test_going_quiet_after_times_were_offered_goes_to_a_person(w):
    w.says("Sounds good, when?", CHECK, offer(0, 1))
    w.time += timedelta(days=13)
    w.desk.check()
    assert w.rec["status"] == "waiting"
    w.time += timedelta(days=2)
    w.desk.check()
    assert w.rec["status"] == "needs_you" and "interested" in w.rec["needs"] and "14 days" in w.rec["needs"]
    assert not w.rec["state"]["crm_logged"] and w.store.lead("payrail")["crm"]["outcome"] != "no_reply"


def test_handing_a_quiet_prospect_back_waits_another_two_weeks(w):
    w.says("Sounds good, when?", CHECK, offer(0, 1))
    w.time += timedelta(days=15)
    w.desk.check()
    w.desk.resolve("payrail", "resume")
    w.desk.check()
    assert w.rec["status"] == "waiting"
    w.time += timedelta(days=15)
    w.desk.check()
    assert w.rec["status"] == "needs_you"
