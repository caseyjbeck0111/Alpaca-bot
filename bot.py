"""Live bot: run once a week (e.g. Monday after the open).

    python3 bot.py          # show what it would buy/sell, place nothing
    python3 bot.py --trade  # actually place the orders

Keys come from APCA_API_KEY_ID / APCA_API_SECRET_KEY. Trades the PAPER
account unless APCA_BASE_URL is set to something else.
"""
import os
import sys
from datetime import date, timedelta

import requests

from strategy import MAX_PER_POSITION, UNIVERSE, daily_closes, headers, pick

BASE = os.environ.get("APCA_BASE_URL", "https://paper-api.alpaca.markets")


def api(method, path, **kw):
    r = requests.request(method, BASE + path, headers=headers(), timeout=30, **kw)
    r.raise_for_status()
    return r.json() if r.text else None


def main(trade):
    if not api("GET", "/v2/clock")["is_open"]:
        print("Market is closed; nothing to do.")
        return
    start = (date.today() - timedelta(days=400)).isoformat()
    closes = daily_closes(UNIVERSE, start).ffill()
    target = pick(closes)
    held = {p["symbol"]: p for p in api("GET", "/v2/positions") if p["symbol"] in UNIVERSE}
    cash = float(api("GET", "/v2/account")["cash"])
    print("Target holdings:", target or "none (all cash)")
    print("Currently held: ", list(held) or "none")

    orders = []
    for s, p in held.items():
        if s not in target:
            orders.append(("sell", s, int(float(p["qty"]))))
            cash += float(p["market_value"])
    for s in target:
        if s not in held:
            px = closes[s].iloc[-1]
            n = int(min(MAX_PER_POSITION, cash) // (px * 1.01))
            if n:
                orders.append(("buy", s, n))
                cash -= n * px

    if not orders:
        print("No changes needed.")
    for side, s, n in orders:
        print(f"{'PLACING' if trade else 'Would place'}: {side} {n} {s}")
        if trade:
            api("POST", "/v2/orders", json={
                "symbol": s, "qty": str(n), "side": side,
                "type": "market", "time_in_force": "day"})


if __name__ == "__main__":
    main("--trade" in sys.argv)
