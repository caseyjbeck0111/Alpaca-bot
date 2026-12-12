"""Swing engine: protect open positions, then look for new entries.

    python -m quant.engine            # preview: print what it would do
    python -m quant.engine --trade    # place orders (paper account)
    python -m quant.engine --flatten  # close every engine position now

Runs once a day after the open. Every position gets a GTC stop that lives on
Alpaca's servers, so protection does not depend on this script running.
Only positions opened by this engine (order ids starting "Q-") are touched.
"""
import math
import os
import sys
import time
from datetime import date

from quant import broker, config, earnings, scan, scoring

log_lines = []


def log(msg=""):
    print(msg, flush=True)
    log_lines.append(msg)


class Engine:
    def __init__(self, trade):
        self.trade = trade
        self.actions = 0

    def act(self, what, fn, *a, **kw):
        """Describe an action; perform it only in trade mode."""
        self.actions += 1
        log(("DO:   " if self.trade else "WOULD: ") + what)
        if self.trade:
            try:
                return fn(*a, **kw)
            except Exception as e:  # keep going; one bad order must not stop protection
                log(f"      failed: {e}")
        return None

    # ---------------------------------------------------------------- setup
    def load(self):
        self.clock = broker.clock()
        self.account = broker.account()
        self.autopilot = os.environ.get("QUANT_AUTOPILOT", "on").strip().lower() != "off"
        owned = broker.owned_symbols()
        self.positions = {p["symbol"]: p for p in broker.positions() if p["symbol"] in owned}
        self.orders = broker.open_orders()
        self.scores, bars, self.universe = scan.build(extra=list(self.positions))
        self.closes = bars.pivot(index="date", columns="symbol", values="close").sort_index()
        h = bars.pivot(index="date", columns="symbol", values="high").sort_index()
        l = bars.pivot(index="date", columns="symbol", values="low").sort_index()
        self.atr = scoring._atr(h, l, self.closes, 14).iloc[-1]
        self.earnings = earnings.upcoming()
        if self.earnings is None:
            log("Earnings data: MISSING (no FINNHUB_API_KEY) - new entries are blocked")
        else:
            log(f"Earnings data: {len(self.earnings):,} upcoming reports loaded")

    def days_to_earnings(self, sym):
        d = (self.earnings or {}).get(sym)
        return earnings.trading_days_until(d) if d else None

    def stops_for(self, sym):
        return [o for o in self.orders if o["symbol"] == sym
                and o["type"] in ("stop", "stop_limit", "trailing_stop")]

    # ------------------------------------------------------------ positions
    def manage(self):
        log(f"\n## Open engine positions: {len(self.positions)}")
        for sym, p in self.positions.items():
            qty = abs(int(float(p["qty"])))
            long = p["side"] == "long"
            entry, price = float(p["avg_entry_price"]), float(p["current_price"])
            atr = float(self.atr.get(sym, float("nan")))
            if not math.isfinite(atr) or atr <= 0:
                atr = entry * 0.03
            gain_atr = (price - entry) / atr * (1 if long else -1)
            stops = self.stops_for(sym)
            exit_side = "sell" if long else "buy"
            dte = self.days_to_earnings(sym)
            log(f"{sym}: {p['side']} {qty} @ {entry:.2f}, now {price:.2f} "
                f"({gain_atr:+.2f} ATR, P&L {float(p['unrealized_pl']):+,.2f})"
                + (f", earnings in {dte} trading days" if dte is not None else ""))

            if dte is not None and 0 <= dte <= config.EARNINGS_EXIT_DAYS:
                for o in stops:
                    self.act(f"cancel stop on {sym}", broker.cancel, o["id"])
                self.act(f"close {sym} before earnings", broker.close_position, sym)
                continue

            trailing = any(o["type"] == "trailing_stop" for o in stops)
            if gain_atr >= config.SCALE_ATR and qty >= 2 and not trailing:
                half = qty // 2
                for o in stops:
                    self.act(f"cancel stop on {sym}", broker.cancel, o["id"])
                if self.trade:
                    time.sleep(1)
                self.act(f"bank {half} {sym} at market (+{gain_atr:.2f} ATR)", broker.submit, "P",
                         symbol=sym, qty=half, side=exit_side, type="market", time_in_force="day")
                if self.trade:
                    time.sleep(2)
                trail = round(config.TRAIL_ATR * atr, 2)
                self.act(f"trailing stop ${trail} on remaining {qty - half} {sym}", broker.submit, "T",
                         symbol=sym, qty=qty - half, side=exit_side, type="trailing_stop",
                         trail_price=trail, time_in_force="gtc")
                continue

            if not stops:
                level = entry - config.STOP_ATR * atr if long else entry + config.STOP_ATR * atr
                if (long and level >= price) or (not long and level <= price):
                    level = price - 0.5 * atr if long else price + 0.5 * atr
                level = round(level, 2)
                self.act(f"repair missing stop: {exit_side} {qty} {sym} stop {level}", broker.submit,
                         "S", symbol=sym, qty=qty, side=exit_side, type="stop",
                         stop_price=level, time_in_force="gtc")
                continue

            if gain_atr >= config.BREAKEVEN_ATR and not trailing:
                for o in stops:
                    sp = float(o.get("stop_price") or 0)
                    if (long and sp < entry) or (not long and sp > entry):
                        self.act(f"raise {sym} stop {sp:.2f} -> breakeven {entry:.2f}",
                                 broker.replace_stop, o["id"], round(entry, 2))

    def flatten(self):
        log(f"\n## Flatten: closing {len(self.positions)} engine positions")
        for sym in self.positions:
            for o in self.stops_for(sym):
                self.act(f"cancel stop on {sym}", broker.cancel, o["id"])
            self.act(f"close {sym}", broker.close_position, sym)

    # -------------------------------------------------------------- entries
    def engine_pl_today(self):
        return sum(float(p.get("unrealized_intraday_pl") or 0) for p in self.positions.values())

    def entries(self):
        log("\n## New entries")
        if not self.autopilot:
            log("Autopilot is OFF (QUANT_AUTOPILOT=off): no new entries.")
            return []
        if self.earnings is None:
            log("Skipped: earnings data unavailable.")
            return []
        pl = self.engine_pl_today()
        if pl <= config.DAILY_LOSS_LIMIT:
            log(f"Circuit breaker: engine P&L today {pl:+,.0f} <= {config.DAILY_LOSS_LIMIT:,}.")
            return []

        exposure = sum(abs(float(p["market_value"])) for p in self.positions.values())
        slots = min(config.MAX_POSITIONS - len(self.positions), config.MAX_NEW_PER_DAY)
        budget = min(config.MAX_EXPOSURE - exposure, float(self.account["buying_power"]) * 0.9)
        spy = self.closes["SPY"].dropna()
        bull = spy.iloc[-1] > spy.iloc[-50:].mean()
        mult = {"long": 1.0 if bull else 0.5, "short": 0.5 if bull else 1.0}
        log(f"Market: SPY {'above' if bull else 'below'} its 50-day average -> "
            f"long size {mult['long']}x, short size {mult['short']}x")
        log(f"Open slots {slots}, budget ${budget:,.0f}, engine P&L today {pl:+,.0f}")
        if slots <= 0 or budget < 500:
            return []

        busy = set(self.positions) | {o["symbol"] for o in self.orders}
        s = self.scores
        cands = [(r.long_score, sym, "long") for sym, r in s[s.setup == "IN_BUY_ZONE"].iterrows()]
        cands += [(r.short_score, sym, "short") for sym, r in s[s.setup == "WEAK_TREND"].iterrows()]
        cands = [c for c in sorted(cands, reverse=True) if c[1] not in busy]
        checked = []
        for c in cands:
            d = self.days_to_earnings(c[1])
            if d is not None and d <= config.EARNINGS_BLACKOUT_DAYS:
                continue
            checked.append(c)
            if len(checked) >= 25:
                break
        snaps = broker.snapshots([c[1] for c in checked]) if checked else {}

        placed = []
        for score, sym, side in checked:
            if len(placed) >= slots or budget < 500:
                break
            why = self.reject(sym, side, snaps.get(sym))
            if why:
                log(f"skip {sym} ({side}, {score:.0f}): {why}")
                continue
            snap = snaps[sym]
            q = snap.get("latestQuote") or {}
            last = float((snap.get("latestTrade") or {}).get("p") or snap["dailyBar"]["c"])
            atr = float(s.loc[sym, "atr14"])
            stop_dist = config.STOP_ATR * atr
            cap = min(config.MAX_PER_POSITION * mult[side], budget)
            qty = int(min(config.RISK_PER_TRADE * mult[side] / stop_dist, cap / last))
            if qty < 1:
                log(f"skip {sym}: position size rounds to 0")
                continue
            # use the quote only if it agrees with the last trade (within 0.5%)
            quote = float(q.get("ap" if side == "long" else "bp") or 0)
            ref = quote if quote and abs(quote / last - 1) <= 0.005 else last
            if side == "long":
                limit = round(ref * (1 + config.ENTRY_SLIPPAGE), 2)
                stop = round(limit - stop_dist, 2)
            else:
                limit = round(ref * (1 - config.ENTRY_SLIPPAGE), 2)
                stop = round(limit + stop_dist, 2)
            o = self.act(
                f"{'buy' if side == 'long' else 'short'} {qty} {sym} limit {limit} "
                f"(score {score:.0f}, stop {stop}, ~${qty * limit:,.0f})",
                broker.submit, "E", symbol=sym, qty=qty, side="buy" if side == "long" else "sell",
                type="limit", limit_price=limit, time_in_force="day")
            placed.append({"order": o, "symbol": sym, "side": side, "stop_dist": stop_dist})
            budget -= qty * limit
        if not placed:
            log("No entries passed the checks.")
        return placed

    def reject(self, sym, side, snap):
        if not snap or not snap.get("dailyBar") or not snap.get("prevDailyBar"):
            return "no live data"
        day, prev = snap["dailyBar"], snap["prevDailyBar"]
        last = float((snap.get("latestTrade") or {}).get("p") or day["c"])
        if abs(day["o"] / prev["c"] - 1) > config.MAX_GAP:
            return f"gap {day['o'] / prev['c'] - 1:+.1%}"
        q = snap.get("latestQuote") or {}
        bid, ask = float(q.get("bp") or 0), float(q.get("ap") or 0)
        if bid > 0 and ask > bid and (ask - bid) / ((ask + bid) / 2) > config.MAX_SPREAD:
            return f"spread {(ask - bid) / ((ask + bid) / 2):.2%}"
        vwap = float(day.get("vw") or 0)
        if vwap and side == "long" and last < vwap:
            return f"below VWAP ({last:.2f} < {vwap:.2f})"
        if vwap and side == "short" and last > vwap:
            return f"above VWAP ({last:.2f} > {vwap:.2f})"
        if side == "short" and sym in self.universe.index and not self.universe.loc[sym, "easy_to_borrow"]:
            return "not easy to borrow"
        return None

    def protect_fills(self, placed):
        """Wait for entries; put a GTC stop on what filled, cancel the rest."""
        live = [p for p in placed if p["order"]]
        if not self.trade or not live:
            return
        log(f"\nWaiting up to {config.FILL_WAIT_SECONDS}s for {len(live)} entries to fill...")
        deadline = time.time() + config.FILL_WAIT_SECONDS
        pending = list(live)
        while pending and time.time() < deadline:
            time.sleep(5)
            pending = [p for p in pending if broker.order(p["order"]["id"])["status"]
                       not in ("filled", "canceled", "expired", "rejected")]
        for p in live:
            o = broker.order(p["order"]["id"])
            if o["status"] not in ("filled", "canceled", "expired", "rejected"):
                self.act(f"cancel unfilled entry {p['symbol']}", broker.cancel, o["id"])
                time.sleep(1)
                o = broker.order(o["id"])
            filled = int(float(o["filled_qty"] or 0))
            if filled:
                fill = float(o["filled_avg_price"])
                side = "sell" if p["side"] == "long" else "buy"
                stop = round(fill - p["stop_dist"] if p["side"] == "long" else fill + p["stop_dist"], 2)
                self.act(f"stop {side} {filled} {p['symbol']} at {stop} (filled {fill:.2f}, GTC)",
                         broker.submit, "S", symbol=p["symbol"], qty=filled, side=side, type="stop",
                         stop_price=stop, time_in_force="gtc")
            else:
                log(f"{p['symbol']}: not filled")


def main():
    trade = "--trade" in sys.argv or "--flatten" in sys.argv
    e = Engine(trade)
    log(f"# Engine run {date.today()} ({'TRADING' if trade else 'preview only'})")
    e.load()
    log(f"Market {'open' if e.clock['is_open'] else 'closed'}; autopilot "
        f"{'ON' if e.autopilot else 'OFF'}; account equity ${float(e.account['equity']):,.0f}")
    if trade and not e.clock["is_open"]:
        log("Market is closed; nothing to do.")
    elif "--flatten" in sys.argv:
        e.flatten()
    else:
        e.manage()
        e.protect_fills(e.entries())
    log(f"\n{e.actions} action(s).")
    os.makedirs("out", exist_ok=True)
    with open("out/engine.md", "w") as f:
        f.write("```\n" + "\n".join(log_lines) + "\n```\n")


if __name__ == "__main__":
    main()
