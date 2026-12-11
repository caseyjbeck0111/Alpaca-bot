"""Momentum rotation strategy, shared by the backtest and the live bot.

Rules (checked once a week):
  1. Universe: a basket of broad, liquid ETFs (stocks, bonds, gold, sectors).
  2. Score each one by its average return over the last 1, 3 and 6 months.
  3. Only consider ETFs trading above their 200-day average (in an uptrend)
     with a positive score.
  4. Hold the top HOLDINGS of them, at most MAX_PER_POSITION dollars each.
     Anything that drops out of the top list is sold. If nothing qualifies,
     stay in cash.
"""
import os
import time

import pandas as pd
import requests

UNIVERSE = [
    "SPY", "QQQ", "IWM", "DIA",          # US stocks
    "EFA", "EEM",                        # international stocks
    "TLT", "IEF",                        # US Treasury bonds
    "GLD",                               # gold
    "XLK", "XLV", "XLE", "XLF", "XLI", "XLP", "XLU",  # US sectors
]
HOLDINGS = 4
MAX_PER_POSITION = 5000.0
LOOKBACKS = (21, 63, 126)   # ~1, 3, 6 months of trading days
TREND_DAYS = 200

DATA_URL = "https://data.alpaca.markets/v2/stocks/bars"


def headers():
    return {
        "APCA-API-KEY-ID": os.environ["APCA_API_KEY_ID"],
        "APCA-API-SECRET-KEY": os.environ["APCA_API_SECRET_KEY"],
    }


def daily_closes(symbols, start, end=None):
    """Split- and dividend-adjusted daily closes, one column per symbol."""
    params = {
        "symbols": ",".join(symbols), "timeframe": "1Day", "start": start,
        "adjustment": "all", "feed": "sip", "limit": 10000,
    }
    if end:
        params["end"] = end
    rows = []
    while True:
        r = requests.get(DATA_URL, params=params, headers=headers(), timeout=30)
        r.raise_for_status()
        body = r.json()
        for sym, bars in (body.get("bars") or {}).items():
            rows += [(b["t"][:10], sym, b["c"]) for b in bars]
        token = body.get("next_page_token")
        if not token:
            break
        params["page_token"] = token
        time.sleep(0.3)
    df = pd.DataFrame(rows, columns=["date", "sym", "close"])
    df["date"] = pd.to_datetime(df["date"])
    return df.pivot(index="date", columns="sym", values="close").sort_index()


def pick(closes):
    """Given closes up to today, return the symbols to hold (best first)."""
    if len(closes) < TREND_DAYS + 1:
        return []
    last = closes.iloc[-1]
    score = sum(last / closes.iloc[-1 - n] - 1 for n in LOOKBACKS) / len(LOOKBACKS)
    trend = closes.iloc[-TREND_DAYS:].mean()
    ok = score[(last > trend) & (score > 0)].dropna()
    return list(ok.sort_values(ascending=False).index[:HOLDINGS])
