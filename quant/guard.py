"""The 1-minute position guard."""
import time
from datetime import datetime, timedelta, timezone

from quant import broker, config, notify, when
from quant.context import occ_parse

STOP_ATR = {"SWL": config.SW_STOP_ATR, "SWS": config.SW_STOP_ATR,
            "WNL": config.WN_STOP_ATR, "WNS": config.WN_STOP_ATR}


def run(ctx):
    ctx.touched = set()
    sweep_orders(ctx)
    for sym, p in list(ctx.positions.items()):
        if p.get("asset_class") == "us_option":
            guard_option(ctx, sym, p)
        else:
            before = ctx.actions
            guard_stock(ctx, sym, p)
            if ctx.actions != before:
                ctx.touched.add(sym)     # orders changed; the shield re-checks next minute
    news_shield(ctx)
    circuit_breaker(ctx)


# ---------------------------------------------------------- order sweep
def sweep_orders(ctx):
    """Chase unfilled entries once at 12 minutes, cancel at 30."""
    now = datetime.now(timezone.utc)
    entries = [o for o in ctx.orders if broker.parse_id(o)[0] in ("E", "C") and o["type"] == "limit"]
    if not entries:
        return
    snaps = broker.snapshots({o["symbol"] for o in entries if len(o["symbol"]) < 10})
    for o in entries:
        kind, bucket = broker.parse_id(o)
        age = (now - datetime.fromisoformat(o["submitted_at"].replace("Z", "+00:00"))).total_seconds() / 60
        sym = o["symbol"]
        # a chased order (kind C) was submitted at minute 12, so it has 18 minutes left
        limit_age = config.CANCEL_AFTER_MIN - (config.CHASE_AFTER_MIN if kind == "C" else 0)
        if age >= limit_age:
            ctx.act(f"cancel stale entry {o['side']} {o['qty']} {sym} ({age:.0f} min)", broker.cancel, o["id"])
            continue
        if kind == "E" and age >= config.CHASE_AFTER_MIN and o["type"] == "limit" and sym in snaps \
                and bucket not in ("CALL", "PUT") and o["id"] not in ctx.chased:
            snap = snaps[sym]
            last = float((snap.get("latestTrade") or {}).get("p") or 0)
            vwap = float((snap.get("dailyBar") or {}).get("vw") or 0)
            buy = o["side"] == "buy"
            ctx.chased.add(o["id"])
            if last and vwap and ((buy and last > vwap) or (not buy and last < vwap)):
                step = config.CHASE_ATR * ctx.atr_of(sym, last)
                new = round(float(o["limit_price"]) + (step if buy else -step), 2)
                ctx.act(f"chase {sym} limit {o['limit_price']} -> {new} (cancel and resubmit)",
                        _chase, ctx, o, new, bucket)

def _chase(ctx, o, new, bucket):
    broker.cancel(o["id"])
    time.sleep(1.5)
    broker.submit("C", bucket, symbol=o["symbol"], qty=o["qty"], side=o["side"], type="limit",
                  limit_price=new, time_in_force="day")


# ---------------------------------------------------------------- stocks
def guard_stock(ctx, sym, p):
    bucket = ctx.bucket(sym)
    qty = abs(int(float(p["qty"])))
    long = p["side"] == "long"
    entry, price = float(p["avg_entry_price"]), float(p["current_price"])
    atr = ctx.atr_of(sym, entry)
    gain_atr = (price - entry) / atr * (1 if long else -1)
    stops = ctx.stops_for(sym)
    exit_side = "sell" if long else "buy"
    t = when.now()

    # time-based exits
    if when.between(config.INTRADAY_FLATTEN, "16:00"):
        if bucket in ("WNL", "WNS"):
            return ctx.exit(sym, qty, "intraday trade, 3:50pm flatten")
        dte = ctx.days_to_earnings(sym)
        if dte is not None and 0 <= dte <= config.EARNINGS_EXIT_DAYS:
            return ctx.exit(sym, qty, f"earnings in {dte} trading day(s)")
    if t.weekday() == 4 and when.between(config.FRIDAY_CUT, "16:00") and bucket in ("SWL", "SWS") \
            and float(p["unrealized_pl"]) < 0:
        return ctx.exit(sym, qty, "losing swing into the weekend")

    trailing = any(o["type"] == "trailing_stop" for o in stops)
    busy = any(broker.parse_id(o)[0] == "P" for o in ctx.pending_for(sym))
    # already banked today? then only make sure the runner has its trailing stop
    scaled = any(broker.parse_id(o)[0] == "P" and o["symbol"] == sym and float(o.get("filled_qty") or 0) > 0
                 for o in ctx.today_orders)
    if scaled and not trailing and not busy:
        for o in stops:
            ctx.act(f"cancel stop on {sym} before trailing", broker.cancel, o["id"])
        if ctx.trade and stops:
            time.sleep(1.5)
        trail = round(config.TRAIL_ATR * atr, 2)
        ctx.act(f"trailing stop ${trail} on remaining {qty} {sym}", broker.submit, "T", bucket,
                symbol=sym, qty=qty, side=exit_side, type="trailing_stop", trail_price=trail,
                time_in_force="gtc")
        return

    # bank half at +1.75 ATR, trail the rest
    if gain_atr >= config.SCALE_ATR and qty >= 2 and not trailing and not busy and not scaled:
        half = qty // 2
        for o in stops:
            ctx.act(f"cancel stop on {sym} before scaling", broker.cancel, o["id"])
        if ctx.trade and stops:
            time.sleep(1.5)
        ctx.orders = [o for o in ctx.orders if o["symbol"] != sym]   # stops just canceled
        ctx.act(f"bank {half} {sym} at market (+{gain_atr:.2f} ATR)", broker.submit, "P", bucket,
                symbol=sym, qty=half, side=exit_side, type="market", time_in_force="day")
        if ctx.trade:
            time.sleep(2)
        trail = round(config.TRAIL_ATR * atr, 2)
        ctx.act(f"trailing stop ${trail} on remaining {qty - half} {sym}", broker.submit, "T", bucket,
                symbol=sym, qty=qty - half, side=exit_side, type="trailing_stop",
                trail_price=trail, time_in_force="gtc")
        return

    # every position must have a stop on Alpaca's servers
    if not stops and not busy:
        dist = STOP_ATR.get(bucket, config.SW_STOP_ATR) * atr
        level = entry - dist if long else entry + dist
        if (long and level >= price) or (not long and level <= price):
            level = price - 0.5 * atr if long else price + 0.5 * atr
        ctx.act(f"place stop: {exit_side} {qty} {sym} at {level:.2f} (GTC)", broker.submit, "S", bucket,
                symbol=sym, qty=qty, side=exit_side, type="stop", stop_price=round(level, 2),
                time_in_force="gtc")
        return

    # breakeven ratchet
    if gain_atr >= config.BREAKEVEN_ATR and not trailing:
        for o in stops:
            sp = float(o.get("stop_price") or 0)
            if (long and sp < entry) or (not long and sp > entry):
                ctx.act(f"stop {sym} {sp:.2f} -> breakeven {entry:.2f}", broker.replace, o["id"],
                        stop_price=round(entry, 2))


# --------------------------------------------------------------- options
def guard_option(ctx, sym, p):
    qty = abs(int(float(p["qty"])))
    plpc = float(p.get("unrealized_plpc") or 0)
    _, expiry, _, _ = occ_parse(sym)
    dte = (expiry - when.now().date()).days
    if plpc >= config.OPT_TAKE_PROFIT:
        ctx.exit(sym, qty, f"option +{plpc:.0%} take profit")
    elif plpc <= config.OPT_STOP_LOSS:
        ctx.exit(sym, qty, f"option {plpc:.0%} stop")
    elif dte <= config.OPT_EXIT_DTE:
        ctx.exit(sym, qty, f"option {dte} days to expiry")


# ----------------------------------------------------------- news shield
def news_shield(ctx):
    stocks = [s for s, p in ctx.positions.items() if p.get("asset_class") != "us_option"
              and s not in ctx.shielded and s not in ctx.touched]
    if not stocks:
        return
    since = min(ctx.news_checked.get(s, (datetime.now(timezone.utc) - timedelta(hours=12)).isoformat())
                for s in stocks)
    try:
        items = broker.news(stocks, since)
    except Exception as e:
        ctx.log(f"news check failed: {e}")
        return
    now = datetime.now(timezone.utc).isoformat()
    for s in stocks:
        ctx.news_checked[s] = now
    for n in items:
        text = f"{n.get('headline', '')} {n.get('summary', '')}".lower()
        hits = [w for w in config.NEWS_WORDS if w in text]
        if not hits:
            continue
        for sym in n.get("symbols", []):
            if sym in stocks and sym not in ctx.shielded:
                tighten(ctx, sym, f"news: {', '.join(hits)} - {n.get('headline', '')[:90]}")


def tighten(ctx, sym, reason):
    p = ctx.positions[sym]
    long = p["side"] == "long"
    qty = abs(int(float(p["qty"])))
    price = float(p["current_price"])
    level = round(price - config.NEWS_STOP_ATR * ctx.atr_of(sym, price) if long
                  else price + config.NEWS_STOP_ATR * ctx.atr_of(sym, price), 2)
    ctx.shielded.add(sym)
    ctx.log(f"SHOCK SHIELD {sym}: {reason}")
    for o in ctx.stops_for(sym):
        if o["type"] == "stop":
            sp = float(o["stop_price"])
            if (long and level > sp) or (not long and level < sp):
                ctx.act(f"tighten {sym} stop {sp:.2f} -> {level:.2f}", broker.replace, o["id"], stop_price=level)
            return
        ctx.act(f"cancel trailing stop on {sym}", broker.cancel, o["id"])
    if ctx.trade:
        time.sleep(1.5)
    ctx.act(f"tight stop {sym} at {level:.2f}", broker.submit, "S", ctx.bucket(sym), symbol=sym, qty=qty,
            side="sell" if long else "buy", type="stop", stop_price=level, time_in_force="gtc")
    notify.email(f"Shock shield: {sym}", f"{reason}\n\nStop tightened to {level:.2f}.")


# ------------------------------------------------------- circuit breaker
def circuit_breaker(ctx):
    pl = ctx.pl_today()
    if pl <= config.DAILY_LOSS_LIMIT and not ctx.blocked:
        ctx.blocked = True
        ctx.log(f"CIRCUIT BREAKER: engine P&L today {pl:+,.0f}; no new entries today")
        notify.email("Circuit breaker tripped",
                     f"Engine P&L today is {pl:+,.2f}, below the {config.DAILY_LOSS_LIMIT:,} limit. "
                     "No new entries for the rest of the day; open positions stay protected.")
