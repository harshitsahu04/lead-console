"""Booking through HubSpot's meetings tool: its open times, its booking, and every way that can go wrong."""
from datetime import datetime, timedelta

import httpx
import pytest

from leaddesk.api import make_calendar
from leaddesk.agent.calendar_ import Calendar, CalendarError
from leaddesk.config import Settings
from leaddesk.storage.hubspot import HubSpot
from leaddesk.agent.scheduling import HubSpotCalendar, SlotTaken

from fakes import NOW, FakeScheduler
from test_outreach import BOOK, CHECK, INBOX, MEERA, THU_3PM, World, offer

at = datetime.fromisoformat
MONTH = timedelta(days=32)
NO_PERMISSION = httpx.Response(403, json={"message": "missing scopes", "errors": [{"context": {"requiredGranularScopes": ["scheduler.meetings.meeting-link.read"]}}]})


def scheduler(now=NOW, page=""):
    fake = FakeScheduler(lambda: now)
    own = Calendar(lambda: [], "", "Asia/Kolkata")
    return fake, HubSpotCalendar(HubSpot("pat-test", fake.client), own, "Asia/Kolkata", 15, page, now=lambda: now)


def book(cal, start=THU_3PM):
    return cal.book(at(start), "Meera", "Shah", MEERA)


# --- open times --------------------------------------------------------------------------------------

def test_open_times_come_from_the_page():
    fake, cal = scheduler()
    fake.take(THU_3PM)
    starts = {a for a, _ in cal.windows(NOW, NOW + MONTH)}
    assert at(THU_3PM) not in starts and at("2026-12-24T15:15:00+05:30") in starts


def test_it_asks_for_every_month_a_meeting_could_fall_in():
    fake, cal = scheduler()
    assert any(a.month == 1 for a, _ in cal.windows(NOW, NOW + MONTH)) and fake.calls.count("times") == 2
    late = at("2027-01-31T12:00:00+05:30")  # 32 days on is in March
    fake, cal = scheduler(late)
    assert any(a.month == 3 for a, _ in cal.windows(late, late + MONTH)) and fake.calls.count("times") == 3


def test_it_uses_the_default_page_or_the_one_you_name():
    fake, cal = scheduler()
    fake.links = [{"slug": "other", "defaultLink": False}, {"slug": "harshit/intro", "defaultLink": True}]
    book(cal)
    assert fake.booked[0]["slug"] == "harshit/intro"
    fake, cal = scheduler(page="other")
    fake.links = [{"slug": "other", "defaultLink": False}, {"slug": "harshit", "defaultLink": True}]
    book(cal)
    assert fake.booked[0]["slug"] == "other"


def test_a_named_page_that_does_not_exist_is_an_error():
    with pytest.raises(CalendarError, match="no scheduling page called 'typo'"):
        scheduler(page="typo")[1].windows(NOW, NOW + MONTH)


def test_without_the_permission_or_a_page_the_old_way_is_used():
    fake, cal = scheduler()
    fake.faults["links"] = [NO_PERMISSION]
    assert cal.windows(NOW, NOW + MONTH) is None
    fake.links = []
    assert cal.windows(NOW, NOW + MONTH) is None
    fake.links = [{"slug": "harshit", "defaultLink": True}]  # added later, picked up without a restart
    assert cal.windows(NOW, NOW + MONTH)


def test_a_disconnected_calendar_is_never_taken_as_free():
    fake, cal = scheduler()
    fake.connected = False
    with pytest.raises(CalendarError, match="connect it again") as e:
        cal.windows(NOW, NOW + MONTH)
    assert not e.value.transient


def test_a_page_without_our_meeting_length_is_an_error():
    fake, cal = scheduler()
    fake.lengths = [30]
    with pytest.raises(CalendarError, match="15-minute"):
        cal.windows(NOW, NOW + MONTH)


# --- booking -----------------------------------------------------------------------------------------

def test_booking_sends_the_details_and_returns_the_meet_link():
    fake, cal = scheduler()
    assert book(cal) == "https://meet.google.com/abc-defg-hij"
    (b,) = fake.booked
    assert (b["firstName"], b["lastName"], b["email"], b["timezone"]) == ("Meera", "Shah", MEERA, "Asia/Kolkata")
    assert b["startTime"] == fake.ms(THU_3PM) and b["duration"] == 15 * 60_000


def test_the_link_may_be_in_the_location_or_missing():
    fake, cal = scheduler()
    fake.answer = {"webConferenceUrl": None, "location": "Join at https://zoom.example/j/1"}
    assert book(cal) == "https://zoom.example/j/1"
    fake, cal = scheduler()
    fake.answer = {"webConferenceUrl": None, "location": "Google Meet"}
    assert book(cal) == ""


@pytest.mark.parametrize("answer", [{"isOffline": True, "calendarEventId": ""}, {"calendarEventId": ""}])
def test_a_booking_that_reached_no_calendar_is_not_a_booking(answer):
    fake, cal = scheduler()
    fake.answer = answer
    with pytest.raises(CalendarError, match="didn't reach your calendar") as e:
        book(cal)
    assert not e.value.transient


def test_a_booking_at_another_time_is_caught():
    fake, cal = scheduler()
    fake.answer = {"start": "2026-12-24T10:30:00Z"}
    with pytest.raises(CalendarError, match="another time"):
        book(cal)


def test_a_slot_someone_else_just_took():
    fake, cal = scheduler()
    fake.take(THU_3PM)
    with pytest.raises(SlotTaken):
        book(cal)


def test_no_answer_and_the_slot_still_open_may_be_tried_again():
    fake, cal = scheduler()
    fake.faults["book"] = ["timeout"]
    with pytest.raises(CalendarError) as e:
        book(cal)
    assert e.value.transient and not fake.booked


def test_a_failed_booking_next_month_looks_at_next_month():
    fake, cal = scheduler()
    fake.faults["book"] = ["timeout"]
    with pytest.raises(CalendarError) as e:
        book(cal, "2027-01-05T15:00:00+05:30")
    assert e.value.transient


@pytest.mark.parametrize("then", [[], [httpx.Response(500)]])
def test_no_answer_and_the_slot_gone_or_unknown_is_never_tried_again(then):
    fake, cal = scheduler()
    fake.faults["book"], fake.faults["times"] = ["late"], then
    with pytest.raises(CalendarError, match="may or may not") as e:
        book(cal)
    assert not e.value.transient and len(fake.booked) == 1


# --- the agent ---------------------------------------------------------------------------------------

@pytest.fixture
def w():
    return through_hubspot(World()).started()


def through_hubspot(w: World) -> World:
    w.hub = FakeScheduler(lambda: w.time)
    w.deps.calendar = HubSpotCalendar(HubSpot("pat-test", w.hub.client), w.deps.calendar, "Asia/Kolkata", 15, now=lambda: w.time)
    return w


def steps(rec):
    return [m["text"] for m in rec["messages"] if m["from"] == "step"]


def test_the_agent_books_in_hubspot(w):
    r = w.says("Does Thursday at 3 work?", ("check_calendar", {"start": THU_3PM}), BOOK)
    assert r["status"] == "booked" and len(w.hub.booked) == 1
    assert r["meeting"] == {"start": THU_3PM, "end": "2026-12-24T15:15:00+05:30", "label": "Thu 24 Dec, 3:00 pm IST", "meet": "https://meet.google.com/abc-defg-hij"}
    last = w.g.sent()[-1]
    assert "Join here: https://meet.google.com/abc-defg-hij" in last["text"] and "invite" in last["text"]
    assert not w.g.invites()  # Google Calendar sends the invite; a second one would show the meeting twice
    assert "Booked Thu 24 Dec, 3:00 pm IST in HubSpot" in steps(r)
    assert w.store.lead("payrail")["crm"]["outcome"] == "meeting_booked" and r["state"]["crm_logged"]


def test_without_a_link_the_email_points_to_the_invite(w):
    w.hub.answer = {"webConferenceUrl": None}
    w.says("Thursday 3pm works", BOOK)
    assert "Join here" not in w.g.sent()[-1]["text"] and "in the invite" in w.g.sent()[-1]["text"]


def test_in_test_mode_the_test_inbox_is_booked():
    w = through_hubspot(World(test_mode=True, test_inbox=INBOX)).started()
    w.says("Thursday 3pm works", BOOK, sender=INBOX)
    (b,) = w.hub.booked
    assert b["email"] == INBOX and b["firstName"] == "[Test] Meera"


def test_a_contact_with_one_name_can_be_booked(w):
    w.store.save_outreach("payrail", {**w.rec, "contact": "Meera"})
    w.says("Thursday 3pm works", BOOK)
    assert w.hub.booked[0]["firstName"] == "Meera" and w.hub.booked[0]["lastName"]


def test_a_busy_time_in_hubspot_is_not_offered(w):
    w.hub.take(THU_3PM)
    heard = []
    r = w.says("Does Thursday at 3 work?", ("check_calendar", {"start": THU_3PM}), lambda h: heard.append(h) or offer(0)(h))
    assert heard[0]["result"] == "busy" and r["status"] == "waiting"


def test_meetings_booked_the_old_way_still_count_as_busy(w):
    w.busy_at(THU_3PM, "2026-12-24T15:30:00+05:30")
    heard = []
    w.says("Does Thursday at 3 work?", ("check_calendar", {"start": THU_3PM}), lambda h: heard.append(h) or offer(0)(h))
    assert heard[0]["result"] == "busy"


def test_a_slot_taken_while_booking_goes_back_to_the_model(w):
    w.hub.faults["book"] = [httpx.Response(400, json={"message": "no longer available"})]
    heard = []

    original = w.hub._do

    def taken_first(name, action):
        if name == "book":
            w.hub.take(THU_3PM)
        return original(name, action)

    w.hub._do = taken_first
    r = w.says("Thursday 3pm works", BOOK, lambda h: heard.append(h) or offer(0)(h))
    assert "busy" in heard[0]["error"] and r["status"] == "waiting" and not w.hub.booked and not r["booking"]


def test_a_timeout_is_retried_once_the_slot_is_seen_open(w):
    w.hub.faults["book"] = ["timeout"]
    assert w.says("Thursday 3pm works", BOOK)["status"] == "booked" and len(w.hub.booked) == 1


def test_a_booking_that_may_have_gone_through_goes_to_a_person(w):
    w.hub.faults["book"] = ["late"]
    r = w.says("Thursday 3pm works", BOOK)
    assert r["status"] == "needs_you" and "may or may not" in r["needs"] and len(w.hub.booked) == 1
    assert len(w.g.sent()) == 1 and not r["meeting"]  # they aren't told it's booked


def test_an_email_that_fails_after_booking_keeps_the_meeting(w):
    w.g.faults["send"] = [httpx.Response(422, json={"message": "bad"})]
    r = w.says("Thursday 3pm works", BOOK)
    assert r["meeting"] and r["status"] == "needs_you" and "is booked" in r["needs"]
    assert w.store.lead("payrail")["crm"]["outcome"] == "meeting_booked"


def test_stopping_mid_booking_never_books_twice(w, monkeypatch):
    def die(*_, **__):
        raise KeyboardInterrupt

    monkeypatch.setattr(w.deps.calendar, "book", die)
    with pytest.raises(KeyboardInterrupt):
        w.says("Thursday 3pm works", BOOK)
    w.time += timedelta(minutes=10)
    w.desk.check()
    assert w.rec["status"] == "needs_you" and "may or may not" in w.rec["needs"] and not w.hub.booked


def test_the_old_way_still_works_without_a_page(w):
    w.hub.links = []
    r = w.says("Thursday 3pm works", CHECK, BOOK)
    assert r["status"] == "booked" and len(w.g.invites()) == 1 and "meet.jit.si" in r["meeting"]["meet"]


# --- settings ----------------------------------------------------------------------------------------

def test_hubspot_books_when_its_key_is_set_unless_turned_off(monkeypatch):
    st = World().store
    assert isinstance(make_calendar(Settings(hubspot_key="pat-test"), st), HubSpotCalendar)
    assert isinstance(make_calendar(Settings(), st), Calendar)
    assert isinstance(make_calendar(Settings(hubspot_key="pat-test", hubspot_page="off"), st), Calendar)
    monkeypatch.setenv("HUBSPOT_MEETING_PAGE", " Off ")
    assert Settings.from_env().hubspot_page == "off"
