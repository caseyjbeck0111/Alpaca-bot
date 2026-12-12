"""Alpaca trading + data API wrapper. Every order this engine sends is tagged
Q-<kind>-<bucket>-<random>, e.g. Q-E-SWL-1a2b3c (E=entry, C=chased entry,
S=stop, T=trailing stop, P=partial profit, X=exit)."""
import uuid
from datetime import datetime, timedelta, timezone

import requests

from quant import config
from quant.data import DATA, TRADING, _headers, get


def _req(method, path, **kw):
    r = requests.request(method, TRADING + path, headers=_headers(), timeout=30, **kw)
    if r.status_code >= 400:
        raise RuntimeError(f"{method} {path} -> {r.status_code}: {r.text}")
    return r.json() if r.text else None


# ------------------------------------------------------------- account
def clock():
    return _req("GET", "/v2/clock")


def account():
    return _req("GET", "/v2/account")


def positions():
    return _req("GET", "/v2/positions")


def portfolio_history(period="1M", timeframe="1D"):
    return _req("GET", "/v2/account/portfolio/history",
                params={"period": period, "timeframe": timeframe, "extended_hours": "false"})


# -------------------------------------------------------------- orders
def open_orders():
    return _req("GET", "/v2/orders", params={"status": "open", "limit": 500, "nested": "false"})


def order(order_id):
    return _req("GET", f"/v2/orders/{order_id}")


def orders_since(after, status="all"):
    out, until = [], None
    while True:
        params = {"status": status, "limit": 500, "after": after, "direction": "desc"}
        if until:
            params["until"] = until
        page = _req("GET", "/v2/orders", params=params)
        out += page
        if len(page) < 500:
            return out
        until = page[-1]["submitted_at"]


def recent_orders(days=120):
    return orders_since((datetime.now(timezone.utc) - timedelta(days=days)).isoformat())


def parse_id(o):
    """(kind, bucket) from our client_order_id, or (None, None) if not ours."""
    cid = o.get("client_order_id") or ""
    if not cid.startswith(config.ORDER_PREFIX):
        return None, None
    parts = cid.split("-")
    if len(parts) >= 4 and parts[2] in config.BUCKETS:
        return parts[1], parts[2]
    return parts[1] if len(parts) > 1 else None, "SWL"   # Phase 2 ids had no bucket


def is_ours(o):
    return parse_id(o)[0] is not None


def owned_buckets(orders):
    """{symbol: bucket} for symbols whose latest filled entry was ours."""
    out = {}
    for o in sorted(orders, key=lambda o: o.get("filled_at") or o["submitted_at"]):
        kind, bucket = parse_id(o)
        if kind in ("E", "C") and float(o.get("filled_qty") or 0) > 0:
            out[o["symbol"]] = bucket
    return out


def new_id(kind, bucket):
    return f"{config.ORDER_PREFIX}{kind}-{bucket}-{uuid.uuid4().hex[:10]}"


def submit(kind, bucket, **o):
    o["client_order_id"] = new_id(kind, bucket)
    for k in ("qty", "limit_price", "stop_price", "trail_price"):
        if k in o:
            o[k] = str(o[k])
    return _req("POST", "/v2/orders", json=o)


def cancel(order_id):
    _req("DELETE", f"/v2/orders/{order_id}")


def replace(order_id, **fields):
    return _req("PATCH", f"/v2/orders/{order_id}", json={k: str(v) for k, v in fields.items()})


def close_position(symbol, qty=None):
    params = {"qty": str(qty)} if qty else None
    return _req("DELETE", f"/v2/positions/{symbol}", params=params)


# ----------------------------------------------------------- market data
def snapshots(symbols):
    out = {}
    symbols = list(symbols)
    for i in range(0, len(symbols), 100):
        out.update(get(f"{DATA}/v2/stocks/snapshots",
                       {"symbols": ",".join(symbols[i:i + 100]), "feed": "iex"}) or {})
    return out


def movers(top=50):
    return get(f"{DATA}/v1beta1/screener/stocks/movers", {"top": top})


def most_actives(top=50):
    return get(f"{DATA}/v1beta1/screener/stocks/most-actives", {"by": "volume", "top": top})


def news(symbols, since):
    if not symbols:
        return []
    body = get(f"{DATA}/v1beta1/news", {"symbols": ",".join(symbols), "start": since,
                                         "limit": 50, "sort": "desc"})
    return body.get("news", [])


# --------------------------------------------------------------- options
def option_contracts(underlying, kind, dte_min, dte_max):
    today = datetime.now(timezone.utc).date()
    params = {"underlying_symbols": underlying, "type": kind, "status": "active",
              "expiration_date_gte": (today + timedelta(days=dte_min)).isoformat(),
              "expiration_date_lte": (today + timedelta(days=dte_max)).isoformat(),
              "limit": 1000}
    return _req("GET", "/v2/options/contracts", params=params).get("option_contracts", [])


def option_snapshots(symbols):
    out = {}
    symbols = list(symbols)
    for i in range(0, len(symbols), 100):
        body = get(f"{DATA}/v1beta1/options/snapshots",
                   {"symbols": ",".join(symbols[i:i + 100]), "feed": "indicative"})
        out.update(body.get("snapshots", {}))
    return out
