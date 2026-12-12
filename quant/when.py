"""New York time helpers, and a guard for the two-cron daylight-saving trick.

GitHub cron runs in UTC, so each scheduled job lists two UTC hours (one for
winter, one for summer). `intended(et_time)` says whether this run's cron
matches the New York time we actually want today.
"""
import os
from datetime import datetime, time, timezone
from zoneinfo import ZoneInfo

ET = ZoneInfo("America/New_York")


def now():
    return datetime.now(ET)


def hm(s):
    h, m = s.split(":")
    return time(int(h), int(m))


def between(start, end, t=None):
    t = (t or now()).time()
    return hm(start) <= t < hm(end)


def intended(et_time):
    """True if the cron that fired maps to `et_time` New York time today."""
    sched = os.environ.get("CRON_SCHEDULE", "")
    if not sched:
        return True  # started by hand
    minute, hour = sched.split()[:2]
    utc_offset = now().utcoffset().total_seconds() / 3600   # -5 winter, -4 summer
    et_hour = (int(hour) + utc_offset) % 24
    want = hm(et_time)
    return int(et_hour) == want.hour and int(minute) == want.minute
