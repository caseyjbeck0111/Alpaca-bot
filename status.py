"""Read-only account report: balances, positions and today's gain/loss."""
import os

import requests

BASE = os.environ.get("APCA_BASE_URL", "https://paper-api.alpaca.markets")
H = {"APCA-API-KEY-ID": os.environ["APCA_API_KEY_ID"],
     "APCA-API-SECRET-KEY": os.environ["APCA_API_SECRET_KEY"]}


def get(path, **params):
    r = requests.get(BASE + path, headers=H, params=params, timeout=30)
    r.raise_for_status()
    return r.json()


a = get("/v2/account")
eq, last = float(a["equity"]), float(a["last_equity"])
print(f"Account value: ${eq:,.2f}   today: {eq - last:+,.2f} ({(eq / last - 1):+.2%})")
print(f"Cash: ${float(a['cash']):,.2f}\n")

pos = get("/v2/positions")
if not pos:
    print("No positions.")
for p in pos:
    print(f"{p['symbol']:<5} {float(p['qty']):>6g} sh  value ${float(p['market_value']):>9,.2f}  "
          f"today {float(p['unrealized_intraday_pl']):>+8,.2f}  "
          f"total {float(p['unrealized_pl']):>+8,.2f} ({float(p['unrealized_plpc']):+.2%})")

print("\nRecent orders:")
for o in get("/v2/orders", status="all", limit=10):
    fill = f"filled at ${float(o['filled_avg_price']):,.2f}" if o["filled_avg_price"] else o["status"]
    print(f"  {o['submitted_at'][:16]}  {o['side']} {o['qty']} {o['symbol']}  {fill}")
