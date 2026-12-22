"""Which meeting times can be offered or booked. Plain rules, so the model never judges a slot itself."""
from collections.abc import Set
from datetime import datetime, time, timedelta
from zoneinfo import ZoneInfo

MAX_DAYS = 30  # Session 4: later dates aren't bookable yet
NOTICE = timedelta(hours=4)
OFFER_AT = (time(10, 30), time(13, 30), time(16, 30))


class Diary:
    def __init__(self, busy: list[tuple[datetime, datetime]], now: datetime, zone: str, minutes: int, hours: tuple[int, int],
                 windows: list[tuple[datetime, datetime]] | None = None):
        self.busy, self.now, self.zone, self.hours = busy, now, ZoneInfo(zone), hours
        self.length = timedelta(minutes=minutes)
        self.windows = windows  # from HubSpot: when a meeting can be booked at all

    def verdict(self, start: datetime) -> str:
        if start < self.now + NOTICE:
            return "too_soon"
        if start > self.now + timedelta(days=MAX_DAYS):
            return "too_far"
        local, end = start.astimezone(self.zone), (start + self.length).astimezone(self.zone)
        opens, closes = self.hours
        in_day = local.date() == end.date() and local.hour >= opens and (end.hour, end.minute) <= (closes, 0)
        if local.weekday() > 4 or not in_day:
            return "outside_hours"
        if any(start < b and a < start + self.length for a, b in self.busy):
            return "busy"
        if self.windows is not None and not any(a <= start and start + self.length <= b for a, b in self.windows):
            return "busy"
        return "free"

    def open_times(self, near: datetime | None = None, skip: Set[str] = frozenset(), limit: int = 9) -> list[datetime]:
        """Free times on working days, the asked-about day and its neighbours first."""
        today = self.now.astimezone(self.zone).date()
        days = [d for d in (today + timedelta(days=i) for i in range(1, MAX_DAYS)) if d.weekday() < 5]
        if near:
            want = near.astimezone(self.zone).date()
            days.sort(key=lambda d: (abs((d - want).days), d))
        out: list[datetime] = []
        for d in days:
            for t in OFFER_AT:
                start = datetime.combine(d, t, self.zone)
                if start.isoformat() not in skip and self.verdict(start) == "free":
                    out.append(start)
            if len(out) >= limit:
                break
        return sorted(out[:limit])


def label(start: datetime, zone: str) -> str:
    """'Thu 24 Dec, 3:00 pm IST'"""
    s = start.astimezone(ZoneInfo(zone))
    name = s.tzname() or ""
    if name[:1] in ("+", "-"):
        z = s.strftime("%z")
        name = f"UTC{z[:3]}:{z[3:5]}"
    return f"{s.strftime('%a')} {s.day} {s.strftime('%b')}, {s.hour % 12 or 12}:{s.minute:02d} {'am' if s.hour < 12 else 'pm'} {name}"
