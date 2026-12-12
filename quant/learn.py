"""Nightly learning: grade closed trades, re-weight pillars, probe mode, ledger.

Trades are rebuilt from Alpaca's fill history (FIFO per symbol), so nothing
depends on this system having been running when the trade happened.
"""
import math
from collections import defaultdict, deque
from datetime import datetime, timedelta, timezone

import numpy as np
import pandas as pd

from quant import broker, config, scoring, state, when

PILLARS = ["stretch", "rs", "volume", "compression"]
DEFAULT = dict(scoring.DEFAULT_WEIGHTS)


# ------------------------------------------------------------- trades
def fills(days=120):
    after = (datetime.now(timezone.utc) - timedelta(days=days)).isoformat()
    out, token = [], None
    while True:
        params = {"activity_types": "FILL", "direction": "asc", "after": after, "page_size": 100}
        if token:
            params["page_token"] = token
        page = broker._req("GET", "/v2/account/activities", params=params) or []
        out += page
        if len(page) < 100:
            return out
        token = page[-1]["id"]


def closed_trades(days=120):
    """FIFO-match fills into closed pieces: {symbol, bucket, entry, exit, pnl}."""
    orders = {o["id"]: o for o in broker.orders_since(
        (datetime.now(timezone.utc) - timedelta(days=days)).isoformat())}
    lots = defaultdict(deque)     # symbol -> deque of [signed_qty, price, bucket, time]
    trades = []
    for f in fills(days):
        o = orders.get(f.get("order_id"))
        if not o:
            continue
        kind, bucket = broker.parse_id(o)
        if kind is None:
            continue                          # not one of ours
        sym, px, t = f["symbol"], float(f["price"]), f["transaction_time"]
        q, sign = float(f["qty"]), (1 if f["side"] == "buy" else -1)
        dq = lots[sym]
        pos = sum(l[0] for l in dq)
        if pos == 0 or (pos > 0) == (sign > 0):
            dq.append([sign * q, px, bucket, t])
            continue
        rem = q
        while rem > 1e-9 and dq:
            lot = dq[0]
            m = min(rem, abs(lot[0]))
            direction = 1 if lot[0] > 0 else -1
            trades.append({"symbol": sym, "bucket": lot[2], "entry": lot[3], "exit": t,
                           "qty": m, "pnl": round((px - lot[1]) * m * direction, 2)})
            lot[0] -= direction * m
            rem -= m
            if abs(lot[0]) < 1e-9:
                dq.popleft()
        if rem > 1e-9:
            dq.append([sign * rem, px, bucket, t])
    return trades


def profit_factor(pnls):
    gains = sum(p for p in pnls if p > 0)
    losses = -sum(p for p in pnls if p < 0)
    if losses == 0:
        return 5.0 if gains > 0 else 0.0
    return min(5.0, gains / losses)


# ------------------------------------------------------- pillar weights
def pillar_ic(ctx):
    """Average daily rank correlation of each pillar with the next 5 days' return."""
    closes, bars = ctx.closes, ctx.bars
    idx = closes.index
    per = {k: [] for k in PILLARS}
    for i in range(len(idx) - 40 - 5, len(idx) - 5):
        t = idx[i]
        sub = bars[bars.date <= t]
        try:
            df = scoring.score(sub)
        except Exception:
            continue
        fwd = (closes.loc[idx[i + 5]] / closes.loc[t] - 1).reindex(df.index)
        for k in PILLARS:
            ok = fwd.notna() & df[f"pl_{k}"].notna()     # rank correlation, no scipy needed
            c = df[f"pl_{k}"][ok].rank().corr(fwd[ok].rank()) if ok.sum() > 30 else None
            if c is not None and math.isfinite(c):
                per[k].append(c)
    return {k: (float(np.mean(v)) if v else 0.0) for k, v in per.items()}


def pillar_pf(trades, entries):
    """Profit factor of swing trades split by each pillar's score at entry."""
    feats = {}
    for e in entries:
        if e["bucket"] in ("SWL", "SWS"):
            feats.setdefault(e["symbol"], []).append(e)
    rows = []
    for t in trades:
        if t["bucket"] not in ("SWL", "SWS"):
            continue
        cands = [e for e in feats.get(t["symbol"], []) if e["date"] <= t["entry"][:10]]
        if not cands:
            continue
        e = max(cands, key=lambda e: e["date"])
        side = "pl_" if t["bucket"] == "SWL" else "ps_"
        rows.append((t["pnl"], {k: e["pillars"].get(side + k, 50) for k in PILLARS}))
    if len(rows) < config.CALIBRATE_MIN_TRADES:
        return None, len(rows)
    out = {}
    for k in PILLARS:
        med = np.median([r[1][k] for r in rows])
        hi = profit_factor([p for p, f in rows if f[k] >= med])
        lo = profit_factor([p for p, f in rows if f[k] < med])
        out[k] = min(2.0, max(0.5, (hi + 0.01) / (lo + 0.01)))
    return out, len(rows)


IC_NOISE = 0.01        # rank correlations below this are indistinguishable from noise
LEARN_SHARE = 0.25     # learned weights only nudge the defaults; defaults keep 75%


def blend(ic, pf):
    raw_ic = {k: max(ic.get(k, 0) - IC_NOISE, 0) for k in PILLARS}
    total = sum(raw_ic.values())
    ic_w = {k: raw_ic[k] / total for k in PILLARS} if total > 0 else dict(DEFAULT)
    # confidence grows with the total signal: a weak 40-day reading earns little say
    share = LEARN_SHARE * min(1.0, total / 0.05)
    w = {k: (1 - share) * DEFAULT[k] + share * ic_w[k] for k in PILLARS}
    if pf:
        pf_total = sum(pf.values())
        pf_w = {k: pf[k] / pf_total for k in PILLARS}
        w = {k: (1 - LEARN_SHARE) * DEFAULT[k] + LEARN_SHARE * (0.5 * ic_w[k] + 0.5 * pf_w[k]) for k in PILLARS}
    w = {k: max(0.10, v) for k, v in w.items()}
    s = sum(w.values())
    return {k: round(v / s, 4) for k, v in w.items()}


# ----------------------------------------------------------- probes
def probe_state(trades, prior):
    out = dict(prior)
    for b in config.BUCKETS:
        pnls = [t["pnl"] for t in trades if t["bucket"] == b][-config.PROBE_WINDOW:]
        if len(pnls) < config.PROBE_WINDOW:
            continue
        pf = profit_factor(pnls)
        if pf < config.PROBE_PF_LOW:
            out[b] = True
        elif pf > config.PROBE_PF_HIGH:
            out[b] = False
    return out


def bucket_stats(trades):
    stats = {}
    for b, label in config.BUCKETS.items():
        pnls = [t["pnl"] for t in trades if t["bucket"] == b]
        if not pnls:
            stats[b] = {"label": label, "trades": 0}
            continue
        stats[b] = {"label": label, "trades": len(pnls),
                    "win_rate": round(sum(p > 0 for p in pnls) / len(pnls), 3),
                    "profit_factor": round(profit_factor(pnls), 2),
                    "pnl": round(sum(pnls), 2),
                    "last15_pf": round(profit_factor(pnls[-config.PROBE_WINDOW:]), 2)}
    return stats


# ----------------------------------------------------------- ledger
def ledger(ctx):
    h = broker.portfolio_history("1M", "1D")
    rows = []
    for ts, eq in zip(h.get("timestamp") or [], h.get("equity") or []):
        if eq:
            d = pd.Timestamp(datetime.fromtimestamp(ts, when.ET).date())
            rows.append((d, float(eq)))
    if not rows:
        return None
    df = pd.DataFrame(rows, columns=["date", "equity"]).set_index("date")
    df["spy"] = ctx.closes["SPY"].reindex(df.index).ffill()
    df["qqq"] = ctx.closes["QQQ"].reindex(df.index).ffill()
    df = df.dropna()
    if len(df) < 2:
        return None
    base = df.iloc[0]
    out = {"start": str(df.index[0].date()), "end": str(df.index[-1].date()),
           "bot_return": round(df.equity.iloc[-1] / base.equity - 1, 4),
           "spy_return": round(df.spy.iloc[-1] / base.spy - 1, 4),
           "qqq_return": round(df.qqq.iloc[-1] / base.qqq - 1, 4),
           "series": [[str(d.date()), round(e, 2), round(s / base.spy * base.equity, 2),
                       round(q / base.qqq * base.equity, 2)]
                      for d, e, s, q in zip(df.index, df.equity, df.spy, df.qqq)]}
    return out


# ------------------------------------------------------------ record
def record_day(ctx):
    """Save today's new entries (with pillar scores) and IV readings."""
    entries = state.load("entries", [])
    entries += ctx.new_entries
    state.save("entries", entries[-2000:])
    hist = state.load("iv_history", {})
    today = str(when.now().date())
    for und, iv in ctx.iv_seen.items():
        hist.setdefault(und, [])
        hist[und] = [x for x in hist[und] if x[0] != today] + [[today, iv]]
        hist[und] = hist[und][-300:]
    state.save("iv_history", hist)


def run(ctx):
    """Full nightly learning pass. Returns the list of closed trades."""
    trades = closed_trades()
    state.save("trades", trades[-3000:])
    entries = state.load("entries", [])
    prior = state.load("model")
    ic = pillar_ic(ctx)
    pf, n = pillar_pf(trades, entries)
    weights = blend(ic, pf)
    probe = probe_state(trades, prior.get("probe", {}))
    model = {"updated": str(when.now().date()), "weights": weights,
             "pillar_ic_40d": {k: round(v, 4) for k, v in ic.items()},
             "pillar_pf_swing": {k: round(v, 3) for k, v in pf.items()} if pf else None,
             "swing_trades_used": n, "probe": probe, "stats": bucket_stats(trades)}
    state.save("model", model)
    ctx.log(f"learn: weights {weights}; probe {[b for b, v in probe.items() if v] or 'none'}")
    lg = ledger(ctx)
    if lg:
        state.save("ledger", lg)
    return trades
