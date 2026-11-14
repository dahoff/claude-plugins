"""Time helpers. The database stores UTC ISO strings; pages show the server's local time."""

from datetime import date, datetime, timedelta, timezone


def parse_iso(iso):
    if not iso:
        return None
    try:
        return datetime.fromisoformat(iso.replace("Z", "+00:00")).astimezone()
    except ValueError:
        return None


def to_utc_iso(dt: datetime) -> str:
    return dt.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def local_midnight(d: date) -> datetime:
    return datetime(d.year, d.month, d.day).astimezone()


def today() -> date:
    return datetime.now().astimezone().date()


RANGES = {"7d": 7, "30d": 30, "90d": 90, "all": None}
RANGE_LABELS = {"7d": "7 days", "30d": "30 days", "90d": "90 days", "all": "All time"}


def range_bounds(key):
    """(first_day, last_day) as local dates for a preset; first_day None means unbounded."""
    days = RANGES.get(key)
    end = today()
    if days is None:
        return None, end
    return end - timedelta(days=days - 1), end


def day_label(d: date) -> str:
    t = today()
    if d == t:
        return "Today"
    if d == t - timedelta(days=1):
        return "Yesterday"
    if d.year == t.year:
        return d.strftime("%A, %B ") + str(d.day)
    return d.strftime("%A, %B ") + str(d.day) + d.strftime(", %Y")


def short_date(dt) -> str:
    if dt is None:
        return ""
    if isinstance(dt, str):
        dt = parse_iso(dt)
        if dt is None:
            return ""
    t = today()
    d = dt.date() if isinstance(dt, datetime) else dt
    if d.year == t.year:
        return d.strftime("%b ") + str(d.day)
    return d.strftime("%b ") + str(d.day) + d.strftime(", %Y")


def clock(dt) -> str:
    if isinstance(dt, str):
        dt = parse_iso(dt)
    return dt.strftime("%H:%M") if dt else ""


def relative(dt) -> str:
    if isinstance(dt, str):
        dt = parse_iso(dt)
    if dt is None:
        return ""
    secs = (datetime.now().astimezone() - dt).total_seconds()
    if secs < 60:
        return "just now"
    if secs < 3600:
        return f"{int(secs // 60)} min ago"
    if secs < 86400:
        h = int(secs // 3600)
        return f"{h} hour{'s' if h != 1 else ''} ago"
    days = (today() - dt.date()).days
    if days == 1:
        return "yesterday"
    if days < 30:
        return f"{days} days ago"
    return short_date(dt)


def duration(start, end) -> str:
    a, b = parse_iso(start) if isinstance(start, str) else start, \
        parse_iso(end) if isinstance(end, str) else end
    if not a or not b:
        return ""
    mins = int((b - a).total_seconds() // 60)
    if mins < 1:
        return "under a minute"
    if mins < 60:
        return f"{mins} min"
    h, m = divmod(mins, 60)
    if h < 24:
        return f"{h} h {m} min" if m else f"{h} h"
    d, h = divmod(h, 24)
    return f"{d} d {h} h"
