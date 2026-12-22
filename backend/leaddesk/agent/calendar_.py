"""The calendar, without an account to connect: what's busy, and the invite that goes out as a file.

Busy means the meetings the agent has booked, plus everything in CALENDAR_ICS_URL if it's set. That's the private
link most calendars offer (in Google Calendar: Settings, your calendar, "Secret address in iCal format").
"""
from collections.abc import Callable
from datetime import date, datetime, time, timedelta
from zoneinfo import ZoneInfo

import httpx
import icalendar
import recurring_ical_events


class CalendarError(Exception):
    def __init__(self, message: str, transient: bool = False):
        super().__init__(message)
        self.transient = transient


class Calendar:
    def __init__(self, conversations: Callable[[], list[dict]], ics_url: str, zone: str, client: httpx.Client | None = None):
        self.conversations, self.url, self.zone = conversations, ics_url, ZoneInfo(zone)
        self.client = client or httpx.Client(timeout=15, follow_redirects=True)

    def busy(self, start: datetime, end: datetime) -> list[tuple[datetime, datetime]]:
        booked = [r["meeting"] for r in self.conversations() if r.get("meeting")]
        return [(datetime.fromisoformat(m["start"]), datetime.fromisoformat(m["end"])) for m in booked] + (self._linked(start, end) if self.url else [])

    def windows(self, start: datetime, end: datetime) -> None:
        """No scheduling page here: any time that isn't busy can be booked."""

    def _linked(self, start: datetime, end: datetime) -> list[tuple[datetime, datetime]]:
        """Any doubt is an error: a calendar we can't read must never look free."""
        try:
            r = self.client.get(self.url)
        except httpx.TransportError as e:
            raise CalendarError(f"your calendar link didn't answer ({type(e).__name__})", transient=True) from e
        if r.status_code != 200:
            raise CalendarError(f"your calendar link answered {r.status_code}", transient=r.status_code == 429 or r.status_code >= 500)
        try:
            events = recurring_ical_events.of(icalendar.Calendar.from_ical(r.text)).between(start, end)
        except (ValueError, IndexError, KeyError) as e:
            raise CalendarError("your calendar link didn't return a calendar") from e
        return [(self._moment(e.start), self._moment(e.end)) for e in events
                if str(e.get("TRANSP", "")).upper() != "TRANSPARENT" and str(e.get("STATUS", "")).upper() != "CANCELLED"]

    def _moment(self, d: date) -> datetime:
        if not isinstance(d, datetime):
            return datetime.combine(d, time(), self.zone)
        return d if d.tzinfo else d.replace(tzinfo=self.zone)


def invite(uid: str, start: datetime, minutes: int, title: str, about: str, link: str, organiser: str, organiser_name: str, guest: str, guest_name: str, now: datetime) -> str:
    """A meeting request that mail apps show with Accept and Decline. Answers go to the conversation's address."""
    utc = ZoneInfo("UTC")
    event = icalendar.Event()
    event.add("uid", uid)
    event.add("dtstamp", now.astimezone(utc))
    event.add("dtstart", start.astimezone(utc))
    event.add("dtend", (start + timedelta(minutes=minutes)).astimezone(utc))
    event.add("summary", title)
    event.add("description", about)
    event.add("location", link)
    event.add("status", "CONFIRMED")
    event.add("sequence", 0)
    host = icalendar.vCalAddress(f"mailto:{organiser}")
    host.params["CN"] = organiser_name
    event["ORGANIZER"] = host
    person = icalendar.vCalAddress(f"mailto:{guest}")
    person.params.update({"CN": guest_name, "ROLE": "REQ-PARTICIPANT", "PARTSTAT": "NEEDS-ACTION", "RSVP": "TRUE"})
    event.add("attendee", person, encode=0)
    cal = icalendar.Calendar()
    cal.add("prodid", "-//Sprinto lead desk//EN")
    cal.add("version", "2.0")
    cal.add("method", "REQUEST")
    cal.add_component(event)
    return cal.to_ical().decode()
