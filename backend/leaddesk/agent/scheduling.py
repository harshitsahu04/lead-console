"""Booking through HubSpot's meetings tool, on the calendar you connected there.

HubSpot knows when you're free, puts the meeting on your calendar with a video link, and your calendar sends the
invite. Without a scheduling page, or without permission to read it, the built-in way in calendar_.py is used.
Trouble with a page that does exist is an error: guessing you're free could book you twice.
"""
import re
from collections.abc import Callable
from datetime import datetime, timedelta, timezone
from urllib.parse import quote
from zoneinfo import ZoneInfo

from ..storage.hubspot import VERSION, HubSpot, HubSpotError
from .calendar_ import Calendar, CalendarError

LINKS = f"/scheduler/{VERSION}/meetings/meeting-links"
Window = tuple[datetime, datetime]


class SlotTaken(Exception):
    """Someone else has this time now, and nothing was booked."""


class HubSpotCalendar:
    def __init__(self, hub: HubSpot, own: Calendar, zone: str, minutes: int, page: str = "", now: Callable[[], datetime] = lambda: datetime.now(timezone.utc)):
        self.hub, self.own, self.zone, self.length, self.wanted = hub, own, zone, timedelta(minutes=minutes), page
        self.now = now
        self.found = ""
        self.busy = own.busy  # meetings booked before HubSpot did it, and CALENDAR_ICS_URL

    def page(self) -> str:
        """The scheduling page's name in its address: the one you chose, or your default. '' if there's none to use."""
        if not self.found:
            status, body = self.hub._req("GET", LINKS, allow=(403,), params={"limit": 100})
            links = body.get("results") or [] if status != 403 else []
            if self.wanted and links:
                if not any(x["slug"] == self.wanted for x in links):
                    raise CalendarError(f"HubSpot has no scheduling page called '{self.wanted}': check HUBSPOT_MEETING_PAGE")
                self.found = self.wanted
            elif links:
                self.found = next((x for x in links if x.get("defaultLink")), links[0])["slug"]
        return self.found

    def windows(self, start: datetime, end: datetime) -> list[Window] | None:
        """When a meeting can be booked, or None without a scheduling page."""
        slug = self.page()
        if not slug:
            return None
        first, last = (t.astimezone(ZoneInfo(self.zone)) for t in (start, end))
        out: list[Window] = []
        for offset in range((last.year - first.year) * 12 + last.month - first.month + 1):  # HubSpot answers one month at a time
            _, body = self.hub._req("GET", f"{LINKS}/book/availability-page/{quote(slug, safe='')}", params={"timezone": self.zone, "monthOffset": offset})
            people = body.get("allUsersBusyTimes") or []
            if people and all(p.get("isOffline") for p in people):
                raise CalendarError("HubSpot can't see your calendar any more: connect it again in HubSpot's calendar settings")
            by_length = (body.get("linkAvailability") or {}).get("linkAvailabilityByDuration") or {}
            if by_length and self._ms(self.length) not in by_length:
                raise CalendarError(f"your HubSpot scheduling page has no {self.length // timedelta(minutes=1)}-minute option")
            slots = (by_length.get(self._ms(self.length)) or {}).get("availabilities") or []
            out += [(self._moment(s["startMillisUtc"]), self._moment(s["endMillisUtc"])) for s in slots]
        return out

    def book(self, start: datetime, first_name: str, last_name: str, email: str) -> str:
        """Books it and returns the video link ('' if HubSpot didn't give one)."""
        details = {"slug": self.page(), "firstName": first_name, "lastName": last_name, "email": email, "startTime": int(start.timestamp() * 1000),
                   "duration": int(self._ms(self.length)), "timezone": self.zone, "guestEmails": [], "formFields": [], "legalConsentResponses": [], "likelyAvailableUserIds": []}
        try:
            _, done = self.hub._req("POST", f"{LINKS}/book", json=details)
        except HubSpotError as e:
            raise self._after_failure(start, e) from e
        if done.get("isOffline") or not done.get("calendarEventId"):
            raise CalendarError("the booking was saved in HubSpot but didn't reach your calendar, so no invite went out. Connect your calendar again in HubSpot")
        if datetime.fromisoformat(done["start"]) != start or datetime.fromisoformat(done["end"]) != start + self.length:
            raise CalendarError(f"HubSpot booked another time than asked ({done['start']}). Check your calendar")
        link = re.search(r"https://\S+", f"{done.get('webConferenceUrl') or ''} {done.get('location') or ''}")
        return link.group() if link else ""

    def _after_failure(self, start: datetime, why: HubSpotError) -> Exception:
        """HubSpot has no way to make a repeat safe, so look at the slot: still open means nothing was booked."""
        try:
            still_open = any(a <= start and start + self.length <= b for a, b in self.windows(self.now(), start) or [])
        except (HubSpotError, CalendarError):
            still_open = None
        if still_open:
            return CalendarError(str(why), transient=why.transient)
        if why.transient:
            return CalendarError(f"{why}. The meeting may or may not be booked: check your calendar before answering")
        return SlotTaken() if still_open is False else CalendarError(str(why))

    @staticmethod
    def _ms(length: timedelta) -> str:
        return str(length // timedelta(milliseconds=1))

    def _moment(self, ms: int) -> datetime:
        return datetime.fromtimestamp(ms / 1000, ZoneInfo(self.zone))
