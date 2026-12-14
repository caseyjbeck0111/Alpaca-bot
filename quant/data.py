"""Alpaca market-data helpers: asset universe and daily bars, rate-limited."""
import os
import re
import time

import pandas as pd
import requests

TRADING = os.environ.get("APCA_BASE_URL", "https://paper-api.alpaca.markets")
DATA = "https://data.alpaca.markets"
EXCHANGES = {"NYSE", "NASDAQ", "AMEX", "ARCA", "BATS"}
# Funds and leveraged products are not stocks; keep them out of the scan.
FUND_NAME = re.compile(
    r"\bETF\b|\bETN\b|\b[1-9](\.\d+)?X\b|\bDaily\b|Leveraged|Inverse|\bFund\b|Trust Units|"
    r"iShares|SPDR|ProShares|Direxion|Invesco|Vanguard|WisdomTree|Global X|Tradr|Defiance|"
    r"GraniteShares|YieldMax|Roundhill|T-Rex|MicroSectors|VanEck|Schwab|First Trust|"
    r"Acquisition Corp|\bUnits?\b|Warrants?|\bRights?\b|Preferred|Depositary Shares, each|Notes due",
    re.IGNORECASE)

_session = requests.Session()
_last_call = [0.0]


def _headers():
    return {
        "APCA-API-KEY-ID": os.environ["APCA_API_KEY_ID"],
        "APCA-API-SECRET-KEY": os.environ["APCA_API_SECRET_KEY"],
    }


def get(url, params=None, tries=5):
    """GET with a ~180 requests/minute ceiling (free plan allows 200)."""
    for attempt in range(tries):
        wait = 0.34 - (time.time() - _last_call[0])
        if wait > 0:
            time.sleep(wait)
        _last_call[0] = time.time()
        r = _session.get(url, params=params, headers=_headers(), timeout=60)
        if r.status_code == 429 or r.status_code >= 500:
            time.sleep(2 ** attempt)
            continue
        r.raise_for_status()
        return r.json()
    r.raise_for_status()


def universe():
    """Active, tradable U.S. stocks and ETFs on the main exchanges."""
    assets = get(f"{TRADING}/v2/assets", {"status": "active", "asset_class": "us_equity"})
    rows = [
        {"symbol": a["symbol"], "name": a.get("name", ""), "exchange": a["exchange"],
         "shortable": a.get("shortable", False), "easy_to_borrow": a.get("easy_to_borrow", False)}
        for a in assets
        if a["tradable"] and a["exchange"] in EXCHANGES and "." not in a["symbol"]
        and "/" not in a["symbol"] and not FUND_NAME.search(a.get("name", ""))
    ]
    return pd.DataFrame(rows).set_index("symbol")


def daily_bars(symbols, start, batch=200, log_every=10, feed="sip"):
    """Adjusted daily OHLCV for many symbols. Returns long DataFrame."""
    out = []
    batches = [symbols[i:i + batch] for i in range(0, len(symbols), batch)]
    for n, chunk in enumerate(batches, 1):
        params = {"symbols": ",".join(chunk), "timeframe": "1Day", "start": start,
                  "adjustment": "all", "feed": feed, "limit": 10000}
        while True:
            body = get(f"{DATA}/v2/stocks/bars", params)
            for sym, bars in (body.get("bars") or {}).items():
                for b in bars:
                    out.append((sym, b["t"][:10], b["o"], b["h"], b["l"], b["c"], b["v"]))
            token = body.get("next_page_token")
            if not token:
                break
            params["page_token"] = token
        if n % log_every == 0 or n == len(batches):
            print(f"  bars: batch {n}/{len(batches)}, {len(out):,} rows", flush=True)
    df = pd.DataFrame(out, columns=["symbol", "date", "open", "high", "low", "close", "volume"])
    df["date"] = pd.to_datetime(df["date"])
    return df
