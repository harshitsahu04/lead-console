"""Busy times without a calendar account: our own bookings, plus an optional private calendar link. And the invite."""
from datetime import datetime, timedelta

import httpx
import icalendar
import pytest

from leaddesk.agent.calendar_ import Calendar, CalendarError, invite

from fakes import NOW

END = NOW + timedelta(days=30)
at = datetime.fromisoformat


def feed(*events: str) -> str:
    return "BEGIN:VCALENDAR\r\nVERSION:2.0\r\nPRODID:x\r\n" + "".join(f"BEGIN:VEVENT\r\nDTSTAMP:20261201T000000Z\r\n{e}\r\nEND:VEVENT\r\n" for e in events) + "END:VCALENDAR\r\n"


def calendar(text=None, status=200, meetings=()):
    records = [{"meeting": m} for m in meetings]
    client = httpx.Client(transport=httpx.MockTransport(lambda _: httpx.Response(status, text=text or "")))
    return Calendar(lambda: records, "https://cal.example/private.ics" if text is not None else "", "Asia/Kolkata", client)


def test_meetings_the_agent_booked_are_busy():
    m = {"start": "2026-12-24T15:00:00+05:30", "end": "2026-12-24T15:15:00+05:30"}
    assert calendar(meetings=[m, None]).busy(NOW, END) == [(at(m["start"]), at(m["end"]))]


def test_events_in_the_linked_calendar_are_busy():
    c = calendar(feed("UID:1\r\nDTSTART:20261224T093000Z\r\nDTEND:20261224T103000Z"))
    assert c.busy(NOW, END) == [(at("2026-12-24T09:30:00+00:00"), at("2026-12-24T10:30:00+00:00"))]


def test_repeating_events_count_every_time():
    c = calendar(feed("UID:1\r\nDTSTART:20261222T043000Z\r\nDTEND:20261222T050000Z\r\nRRULE:FREQ=DAILY;COUNT=3"))
    assert [a.day for a, _ in c.busy(NOW, END)] == [22, 23, 24]


def test_free_and_cancelled_events_do_not_block():
    c = calendar(feed("UID:1\r\nDTSTART:20261224T093000Z\r\nDTEND:20261224T103000Z\r\nTRANSP:TRANSPARENT", "UID:2\r\nDTSTART:20261224T093000Z\r\nDTEND:20261224T103000Z\r\nSTATUS:CANCELLED"))
    assert c.busy(NOW, END) == []


def test_an_all_day_event_blocks_the_local_day():
    ((a, b),) = calendar(feed("UID:1\r\nDTSTART;VALUE=DATE:20261224\r\nDTEND;VALUE=DATE:20261225")).busy(NOW, END)
    assert a == at("2026-12-24T00:00:00+05:30") and b == at("2026-12-25T00:00:00+05:30")


@pytest.mark.parametrize("text,status,transient", [("", 503, True), ("", 404, False), ("<html>sign in</html>", 200, False)])
def test_a_calendar_that_cannot_be_read_is_never_treated_as_free(text, status, transient):
    with pytest.raises(CalendarError) as e:
        calendar(text, status).busy(NOW, END)
    assert e.value.transient is transient


def test_the_invite_is_a_real_meeting_request():
    text = invite("uid-1", at("2026-12-24T15:00:00+05:30"), 15, "Sprinto and Payrail; intro, call", "Join: https://meet.example/x", "https://meet.example/x",
                  "payrail-1@desk.example", "Harshit", "meera@payrail.io", "Meera Shah", NOW)
    cal = icalendar.Calendar.from_ical(text)
    (event,) = cal.walk("VEVENT")
    assert cal["METHOD"] == "REQUEST" and event["UID"] == "uid-1" and event["SUMMARY"] == "Sprinto and Payrail; intro, call"
    assert event.decoded("DTSTART") == at("2026-12-24T09:30:00+00:00") and event.decoded("DTEND") == at("2026-12-24T09:45:00+00:00")
    assert event["ORGANIZER"] == "mailto:payrail-1@desk.example" and event["ATTENDEE"] == "mailto:meera@payrail.io" and event["ATTENDEE"].params["RSVP"] == "TRUE"
    assert event["LOCATION"] == "https://meet.example/x"
