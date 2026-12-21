"""Two kinds of times live in the database, both as naive datetimes:

* Automatic timestamps (created_at, posted_at, session expiry) are UTC, from
  datetime.utcnow(). Send them with utc_iso() so browsers know they're UTC and
  show them in the viewer's own time zone.
* Times an organizer types in (registration open/close, event start/end,
  payment due, a game's scheduled time) are wall-clock times at the event, in
  EVENT_TZ. Compare them with event_now(), never with utcnow().
"""
import os
from datetime import datetime, timedelta, timezone

EVENT_TZ = os.environ.get("EVENT_TZ", "America/Chicago")


def event_now() -> datetime:
    """Current wall-clock time at the event, naive, comparable with organizer-entered times."""
    try:
        from zoneinfo import ZoneInfo
        return datetime.now(ZoneInfo(EVENT_TZ)).replace(tzinfo=None)
    except Exception:  # no tz database: fall back to UTC-6
        return datetime.utcnow() - timedelta(hours=6)


def utc_iso(dt):
    """ISO string for a naive-UTC timestamp, marked as UTC ('...+00:00'); None stays None."""
    if dt is None:
        return None
    return dt.replace(tzinfo=timezone.utc).isoformat()
