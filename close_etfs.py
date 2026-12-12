"""One-time: sell every position held from the retired ETF bot (its 16 funds)."""
from quant import broker
from strategy import UNIVERSE

if not broker.clock()["is_open"]:
    raise SystemExit("Market is closed; nothing sold.")
held = [p for p in broker.positions() if p["symbol"] in UNIVERSE]
if not held:
    print("No ETF-bot positions left.")
for p in held:
    broker.close_position(p["symbol"])
    print(f"Sold {p['qty']} {p['symbol']} (about ${float(p['market_value']):,.2f}, "
          f"P&L {float(p['unrealized_pl']):+,.2f})")
