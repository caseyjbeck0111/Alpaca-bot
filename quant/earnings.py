"""Upcoming earnings dates from Finnhub (free plan)."""
import os
import time
from datetime import date, timedelta

import numpy as np
import requests

URL = "https://finnhub.io/api/v1/calendar/earnings"


def upcoming(days=95):
    """{symbol: next earnings date} for the coming `days`, or None without a key."""
    key = os.environ.get("FINNHUB_API_KEY", "").strip()
    if not key:
        return None
    out = {}
    start = date.today()
    while start < date.today() + timedelta(days=days):
        end = start + timedelta(days=6)
        r = requests.get(URL, params={"from": start.isoformat(), "to": end.isoformat(),
                                      "token": key}, timeout=30)
        if r.status_code == 429:
            time.sleep(5)
            continue
        r.raise_for_status()
        for e in r.json().get("earningsCalendar") or []:
            d = date.fromisoformat(e["date"])
            if e.get("symbol") and (e["symbol"] not in out or d < out[e["symbol"]]):
                out[e["symbol"]] = d
        start = end + timedelta(days=1)
        time.sleep(1.1)
    return out


def trading_days_until(d, today=None):
    today = today or date.today()
    return int(np.busday_count(today, d)) if d >= today else -1
