"""The 5-minute entry scanners: swing, intraday momentum (WIDENET), options."""
import math
from datetime import date

from quant import broker, config, when
from quant.context import occ_parse


def run(ctx):
    if not ctx.autopilot:
        return ctx.log("autopilot OFF: no new entries")
    if ctx.blocked:
        return ctx.log("circuit breaker: no new entries")
    # each scanner is isolated: a failure in one must not stop the others
    for name, fn in (("swing", swing), ("widenet", widenet), ("options", options)):
        try:
            fn(ctx)
        except Exception as e:
            ctx.log(f"{name} scan error, skipped this pass: {e}")


def budget(ctx):
    return min(config.MAX_EXPOSURE - ctx.exposure(), float(ctx.account["buying_power"]) * 0.9)


def busy_symbols(ctx):
    held = set(ctx.positions) | {o["symbol"] for o in ctx.orders}
    return held | {occ_parse(s)[0] for s in held if len(s) > 10}


def quote_checks(ctx, sym, side, snap, max_gap=True):
    if not snap or not snap.get("dailyBar") or not snap.get("prevDailyBar"):
        return "no live data"
    day, prev = snap["dailyBar"], snap["prevDailyBar"]
    last = float((snap.get("latestTrade") or {}).get("p") or day["c"])
    if max_gap and abs(day["o"] / prev["c"] - 1) > config.MAX_GAP:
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
    if side == "short" and not (sym in ctx.universe.index and ctx.universe.loc[sym, "easy_to_borrow"]):
        return "not easy to borrow"
    return None


def place(ctx, bucket, sym, side, snap, stop_atr, risk, cap, note):
    last = float((snap.get("latestTrade") or {}).get("p") or snap["dailyBar"]["c"])
    atr = ctx.atr_of(sym, last)
    mult = ctx.size_mult(bucket, side)
    qty = int(min(risk * mult / (stop_atr * atr), cap * mult / last))
    if qty < 1:
        ctx.log(f"skip {sym}: size rounds to 0")
        return 0
    q = snap.get("latestQuote") or {}
    quote = float(q.get("ap" if side == "long" else "bp") or 0)
    ref = quote if quote and abs(quote / last - 1) <= 0.005 else last
    limit = round(ref * (1 + config.ENTRY_SLIPPAGE) if side == "long" else ref * (1 - config.ENTRY_SLIPPAGE), 2)
    probe = " PROBE 0.25x" if ctx.probe.get(bucket) else ""
    ctx.act(f"[{bucket}{probe}] {'buy' if side == 'long' else 'short'} {qty} {sym} limit {limit} "
            f"(~${qty * limit:,.0f}; {note})", broker.submit, "E", bucket, symbol=sym, qty=qty,
            side="buy" if side == "long" else "sell", type="limit", limit_price=limit, time_in_force="day")
    ctx.orders.append({"symbol": sym, "type": "limit", "client_order_id": "", "side": "buy"})
    if ctx.trade:
        row = ctx.scores.loc[sym]
        ctx.new_entries.append({"symbol": sym, "bucket": bucket, "side": side,
                                "date": str(when.now().date()),
                                "pillars": {k: float(row[k]) for k in row.index if k[:3] in ("pl_", "ps_")}})
    return qty * limit


# ----------------------------------------------------------------- swing
def swing(ctx):
    if not when.between(*config.SW_ENTRY_WINDOW):
        return
    if ctx.earnings is None:
        return ctx.log("swing: earnings data missing, skipped")
    held = sum(1 for s in ctx.positions if ctx.bucket(s) in ("SWL", "SWS"))
    slots = min(config.SW_MAX_POSITIONS - held, config.SW_MAX_NEW_PER_DAY - ctx.entries_today({"SWL", "SWS"}))
    money = budget(ctx)
    if slots <= 0 or money < 500:
        return
    s, busy = ctx.scores, busy_symbols(ctx)
    cands = [(r.long_score, sym, "long", "SWL") for sym, r in s[s.setup == "IN_BUY_ZONE"].iterrows()]
    cands += [(r.short_score, sym, "short", "SWS") for sym, r in s[s.setup == "WEAK_TREND"].iterrows()]
    cands = [c for c in sorted(cands, reverse=True) if c[1] not in busy
             and not (ctx.days_to_earnings(c[1]) is not None
                      and ctx.days_to_earnings(c[1]) <= config.EARNINGS_BLACKOUT_DAYS)][:25]
    if not cands:
        return
    snaps = broker.snapshots([c[1] for c in cands])
    placed_per_bucket = {}
    for score, sym, side, bucket in cands:
        if slots <= 0 or money < 500:
            break
        if ctx.probe.get(bucket) and placed_per_bucket.get(bucket):
            continue   # probe mode: one quarter-size test trade per run
        why = quote_checks(ctx, sym, side, snaps.get(sym))
        if why:
            ctx.log(f"swing skip {sym} ({side} {score:.0f}): {why}")
            continue
        spent = place(ctx, bucket, sym, side, snaps[sym], config.SW_STOP_ATR, config.SW_RISK_PER_TRADE,
                      min(config.SW_MAX_PER_POSITION, money), f"score {score:.0f}")
        if spent:
            money -= spent
            slots -= 1
            placed_per_bucket[bucket] = 1


# ------------------------------------------------------ intraday momentum
def widenet(ctx):
    if not when.between(*config.WN_ENTRY_WINDOW):
        return
    held = sum(1 for s in ctx.positions if ctx.bucket(s) in ("WNL", "WNS"))
    slots = config.WN_MAX_POSITIONS - held
    money = budget(ctx)
    if slots <= 0 or money < 500:
        return
    try:
        mv, act = broker.movers(), broker.most_actives()
    except Exception as e:
        return ctx.log(f"widenet: screener unavailable ({e})")
    pool = {m["symbol"]: "long" for m in mv.get("gainers", [])}
    pool.update({m["symbol"]: "short" for m in mv.get("losers", [])})
    for m in act.get("most_actives", []):
        pool.setdefault(m["symbol"], None)
    busy = busy_symbols(ctx)
    syms = [s for s in pool if s in ctx.universe.index and s not in busy]
    if not syms:
        return
    snaps = broker.snapshots(syms)
    picks = []
    for sym in syms:
        snap = snaps.get(sym) or {}
        day, prev = snap.get("dailyBar"), snap.get("prevDailyBar")
        if not day or not prev:
            continue
        last = float((snap.get("latestTrade") or {}).get("p") or day["c"])
        move = last / prev["c"] - 1
        side = "long" if move > 0 else "short"
        if last < 5 or not (config.WN_MIN_MOVE <= abs(move) <= config.WN_MAX_MOVE):
            continue
        if side == "long" and last < day["h"] * (1 - config.WN_NEAR_HIGH):
            continue
        if side == "short" and last > day["l"] * (1 + config.WN_NEAR_HIGH):
            continue
        rv = ctx.rvol(sym, day["v"])
        if rv < config.WN_MIN_RVOL:
            continue
        why = quote_checks(ctx, sym, side, snap, max_gap=False)
        if why:
            ctx.log(f"widenet skip {sym} ({move:+.1%}): {why}")
            continue
        picks.append((rv * abs(move), sym, side, move, rv))
    placed = {}
    for _, sym, side, move, rv in sorted(picks, reverse=True):
        bucket = "WNL" if side == "long" else "WNS"
        if slots <= 0 or money < 500 or (ctx.probe.get(bucket) and placed.get(bucket)):
            continue
        spent = place(ctx, bucket, sym, side, snaps[sym], config.WN_STOP_ATR, config.WN_RISK_PER_TRADE,
                      min(config.WN_MAX_PER_POSITION, money), f"move {move:+.1%}, RVOL {rv:.1f}x")
        if spent:
            money -= spent
            slots -= 1
            placed[bucket] = 1


# --------------------------------------------------------------- options
def options(ctx):
    if not when.between(*config.OPT_ENTRY_WINDOW):
        return
    if ctx.earnings is None:
        return
    held = [s for s in ctx.positions if ctx.positions[s].get("asset_class") == "us_option"]
    slots = config.OPT_MAX_POSITIONS - len(held)
    if slots <= 0:
        return
    s, busy = ctx.scores, busy_symbols(ctx)
    cands = [(r.long_score, sym, "CALL") for sym, r in s[s.setup == "IN_BUY_ZONE"].iterrows()]
    cands += [(r.short_score, sym, "PUT") for sym, r in s[s.setup == "WEAK_TREND"].iterrows()]
    cands = [c for c in sorted(cands, reverse=True) if c[1] not in busy
             and not (ctx.days_to_earnings(c[1]) is not None
                      and ctx.days_to_earnings(c[1]) <= config.OPT_DTE[1])][:8]
    if not cands:
        return
    snaps = broker.snapshots([c[1] for c in cands])
    placed = {}
    for score, und, bucket in cands:
        if slots <= 0 or (ctx.probe.get(bucket) and placed.get(bucket)):
            continue
        snap = snaps.get(und) or {}
        if not snap.get("dailyBar"):
            continue
        price = float((snap.get("latestTrade") or {}).get("p") or snap["dailyBar"]["c"])
        rv = ctx.rvol(und, snap["dailyBar"]["v"])
        if rv < config.OPT_MIN_RVOL:
            ctx.log(f"options skip {und}: volume pace {rv:.2f}x")
            continue
        pick = choose_contract(ctx, und, bucket, price)
        if isinstance(pick, str):
            ctx.log(f"options skip {und}: {pick}")
            continue
        contract, ask, bid, iv, ivr, how = pick
        mid = round((ask + bid) / 2, 2)
        mult = ctx.size_mult(bucket, "long" if bucket == "CALL" else "short")
        qty = int(config.OPT_BUDGET_PER_TRADE * mult // (mid * 100))
        if qty < 1:
            ctx.log(f"options skip {und}: one contract costs ${mid * 100:,.0f}")
            continue
        ctx.act(f"[{bucket}] buy {qty} {contract} limit {mid} (~${qty * mid * 100:,.0f}; "
                f"score {score:.0f}, IV {iv:.0%}, {how} {ivr:.0f})", broker.submit, "E", bucket,
                symbol=contract, qty=qty, side="buy", type="limit", limit_price=mid, time_in_force="day")
        slots -= 1
        placed[bucket] = 1


def choose_contract(ctx, und, bucket, price):
    kind = "call" if bucket == "CALL" else "put"
    try:
        cs = broker.option_contracts(und, kind, *config.OPT_DTE)
    except Exception as e:
        return f"no contracts ({e})"
    cs = [c for c in cs if int(c.get("open_interest") or 0) >= config.OPT_MIN_OPEN_INTEREST]
    if not cs:
        return "no liquid contracts"
    target = min({c["expiration_date"] for c in cs}, key=lambda d: abs(
        (date.fromisoformat(d) - when.now().date()).days - 30))
    cs = [c for c in cs if c["expiration_date"] == target]
    strike = lambda c: float(c["strike_price"])
    above = sorted([c for c in cs if strike(c) >= price], key=strike)
    below = sorted([c for c in cs if strike(c) <= price], key=strike, reverse=True)
    near = (above if kind == "call" else below)[:2] or sorted(cs, key=lambda c: abs(strike(c) - price))[:2]
    snaps = broker.option_snapshots([c["symbol"] for c in near])
    for c in near:
        sn = snaps.get(c["symbol"]) or {}
        q = sn.get("latestQuote") or {}
        bid, ask = float(q.get("bp") or 0), float(q.get("ap") or 0)
        iv = float(sn.get("impliedVolatility") or 0)
        if not (bid > 0 and ask > bid) or (ask - bid) / ((ask + bid) / 2) > config.OPT_MAX_SPREAD:
            continue
        if not iv or not math.isfinite(iv):
            continue
        ivr, how = ctx.iv_rank(und, iv)
        ctx.iv_seen[und] = iv              # always record, so the history builds up
        if ivr is None:
            return f"off until IV history builds ({how}); the 65% IV-rank rule needs 60 readings"
        if ivr > config.OPT_MAX_IV_RANK:
            return f"implied volatility too high ({how} {ivr:.0f})"
        return c["symbol"], ask, bid, iv, ivr, how
    return "spreads too wide"
