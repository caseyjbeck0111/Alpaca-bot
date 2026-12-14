"""Everything the guard and entry scanners share during a trading session."""
import math
import os
import time
from datetime import date, datetime, timedelta, timezone

from quant import broker, config, data, earnings, macro, scan, scoring, state, when


def occ_parse(sym):
    """'AAPL250117C00150000' -> ('AAPL', date, 'C', 150.0)."""
    i = len(sym) - 15
    from datetime import date
    return sym[:i], date(2000 + int(sym[i:i + 2]), int(sym[i + 2:i + 4]), int(sym[i + 4:i + 6])), \
        sym[i + 6], int(sym[i + 7:]) / 1000


class Context:
    def __init__(self, trade):
        self.trade = trade
        self.lines = []          # log for job summary / dashboard
        self.events = []         # notable actions (for emails)
        self.actions = 0
        self.blocked = False     # daily loss limit hit
        self.alerted = set()
        self.news_checked = {}   # symbol -> iso time
        self.shielded = set()
        self.chased = set()
        self.touched = set()     # symbols changed this pass
        self.new_entries = []   # saved nightly so learning can see pillar scores
        self.iv_seen = {}
        self.autopilot = True

    # ----------------------------------------------------------- logging
    def log(self, msg=""):
        line = f"{when.now():%H:%M} {msg}" if msg else ""
        print(line, flush=True)
        self.lines.append(line)

    def act(self, what, fn, *a, **kw):
        self.actions += 1
        self.log(("DO    " if self.trade else "WOULD ") + what)
        self.events.append(f"{when.now():%H:%M} {what}")
        if self.trade:
            try:
                return fn(*a, **kw)
            except Exception as e:  # one failed order must not stop the guard
                self.log(f"      failed: {e}")
        return None

    # ------------------------------------------------------------- setup
    def load(self):
        self.model = state.load("model")
        self.weights = self.model.get("weights")
        self.probe = self.model.get("probe", {})
        self.owned = broker.owned_buckets(broker.recent_orders())
        held = [s for s in self.owned if len(s) < 10]
        self.scores, bars, self.universe = scan.build(extra=held, weights=self.weights, days=220)
        self.bars = bars
        piv = lambda f: bars.pivot(index="date", columns="symbol", values=f).sort_index()
        self.closes, self.highs, self.lows, self.vols = piv("close"), piv("high"), piv("low"), piv("volume")
        self.atr = scoring._atr(self.highs, self.lows, self.closes, 14).iloc[-1]
        self.avgvol = self.vols.iloc[-20:].mean()
        # Today's snapshot volume comes from the IEX feed (free plan), which carries a small
        # fraction of consolidated volume. Compare it with IEX history, never with SIP history.
        self.avgvol_iex = None
        try:
            since = (date.today() - timedelta(days=40)).isoformat()
            iex = data.daily_bars(list(self.scores.index), since, feed="iex", log_every=50)
            self.avgvol_iex = iex.sort_values("date").groupby("symbol")["volume"].apply(
                lambda v: v.tail(20).mean())
        except Exception as e:
            self.log(f"IEX volume history unavailable ({e}); volume checks will block entries")
        self.hv20 = self.closes.pct_change().iloc[-20:].std() * math.sqrt(252)
        self.earnings = earnings.upcoming()
        self.iv_history = state.load("iv_history")
        try:
            eq = broker.portfolio_history("1M", "1D").get("equity") or []
        except Exception:
            eq = []
        self.breadth = macro.breadth(self.scores)
        self.weather = macro.weather(self.closes, self.breadth, eq)
        self.log(f"Loaded {len(self.scores):,} scored stocks; earnings "
                 f"{'MISSING' if self.earnings is None else f'{len(self.earnings):,} reports'}")
        for n in self.weather["notes"]:
            self.log(f"weather: {n}")
        self.log(f"size multipliers: long {self.weather['long']}x, short {self.weather['short']}x")

    def refresh(self):
        self.account = broker.account()
        self.all_positions = broker.positions()
        self.orders = broker.open_orders()
        today = datetime.now(timezone.utc).replace(hour=0, minute=0, second=0).isoformat()
        self.today_orders = broker.orders_since(today)
        self.owned.update(broker.owned_buckets(self.today_orders))
        self.positions = {p["symbol"]: p for p in self.all_positions if p["symbol"] in self.owned}

    # ----------------------------------------------------------- helpers
    def bucket(self, sym):
        return self.owned.get(sym, "SWL")

    def atr_of(self, sym, fallback_price):
        a = float(self.atr.get(sym, float("nan")))
        return a if math.isfinite(a) and a > 0 else fallback_price * 0.03

    def days_to_earnings(self, sym):
        d = (self.earnings or {}).get(sym)
        return earnings.trading_days_until(d) if d else None

    def stops_for(self, sym):
        return [o for o in self.orders if o["symbol"] == sym
                and o["type"] in ("stop", "stop_limit", "trailing_stop")]

    def pending_for(self, sym):
        return [o for o in self.orders if o["symbol"] == sym]

    def pl_today(self):
        """Engine P&L today: account change minus positions that are not ours."""
        total = float(self.account["equity"]) - float(self.account["last_equity"])
        other = sum(float(p.get("unrealized_intraday_pl") or 0)
                    for p in self.all_positions if p["symbol"] not in self.owned)
        return total - other

    def exposure(self):
        return sum(abs(float(p["market_value"])) for p in self.positions.values()
                   if p.get("asset_class") != "us_option")

    def size_mult(self, bucket, side):
        m = self.weather["long" if side == "long" else "short"]
        if self.probe.get(bucket):
            m *= config.PROBE_MULT
        return m

    def entries_today(self, buckets):
        return sum(1 for o in self.today_orders
                   if broker.parse_id(o)[0] == "E" and broker.parse_id(o)[1] in buckets)

    def exit(self, sym, qty, reason):
        """Cancel the symbol's resting orders, then exit at market with a tagged order."""
        p = self.positions.get(sym) or {}
        long = p.get("side", "long") == "long"
        for o in self.pending_for(sym):
            self.act(f"cancel {o['type']} order on {sym}", broker.cancel, o["id"])
        if self.trade and self.pending_for(sym):
            time.sleep(1.5)
        self.act(f"exit {qty} {sym} at market ({reason})", broker.submit, "X", self.bucket(sym),
                 symbol=sym, qty=qty, side="sell" if long else "buy", type="market",
                 time_in_force="day")
        self.orders = [o for o in self.orders if o["symbol"] != sym]

    def rvol(self, sym, day_volume):
        """Today's volume vs the 20-day average, adjusted for time of day."""
        if self.avgvol_iex is None:
            return 0.0
        avg = float(self.avgvol_iex.get(sym, 0) or 0)
        if not avg:
            return 0.0
        t = when.now()
        minutes = max(1, min(390, (t.hour - 9) * 60 + t.minute - 30))
        # volume is front-loaded: ~25% trades in the first hour, U-shaped after
        frac = min(1.0, 0.25 * min(minutes, 60) / 60 + 0.75 * max(0, minutes - 60) / 330)
        return day_volume / (avg * max(frac, 0.02))

    def iv_rank(self, underlying, iv):
        hist = [x[1] for x in self.iv_history.get(underlying, [])]
        if len(hist) >= 60:
            lo, hi = min(hist + [iv]), max(hist + [iv])
            return 100 * (iv - lo) / (hi - lo) if hi > lo else 50, "IV rank"
        hv = float(self.hv20.get(underlying, 0) or 0)
        if not hv:
            return 50, "no history"
        # proxy until a year of IV history exists: IV relative to realized vol
        return max(0, min(100, (iv / hv - 0.8) / 0.8 * 100)), "IV/HV proxy"
