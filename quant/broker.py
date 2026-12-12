"""Thin Alpaca trading API wrapper. Every order this engine sends is tagged."""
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


def clock():
    return _req("GET", "/v2/clock")


def account():
    return _req("GET", "/v2/account")


def positions():
    return _req("GET", "/v2/positions")


def open_orders():
    return _req("GET", "/v2/orders", params={"status": "open", "limit": 500, "nested": "true"})


def order(order_id):
    return _req("GET", f"/v2/orders/{order_id}")


def recent_orders(days=120):
    after = (datetime.now(timezone.utc) - timedelta(days=days)).isoformat()
    out, until = [], None
    while True:
        params = {"status": "all", "limit": 500, "after": after, "direction": "desc"}
        if until:
            params["until"] = until
        page = _req("GET", "/v2/orders", params=params)
        out += page
        if len(page) < 500:
            return out
        until = page[-1]["submitted_at"]


def is_ours(o):
    return (o.get("client_order_id") or "").startswith(config.ORDER_PREFIX)


def owned_symbols():
    """Symbols this engine has ever bought or shorted (filled) recently."""
    return {o["symbol"] for o in recent_orders() if is_ours(o) and float(o["filled_qty"] or 0) > 0}


def submit(kind, **o):
    o["client_order_id"] = f"{config.ORDER_PREFIX}{kind}-{uuid.uuid4().hex[:12]}"
    for k in ("qty", "limit_price", "stop_price", "trail_price"):
        if k in o:
            o[k] = str(o[k])
    return _req("POST", "/v2/orders", json=o)


def cancel(order_id):
    _req("DELETE", f"/v2/orders/{order_id}")


def replace_stop(order_id, stop_price):
    return _req("PATCH", f"/v2/orders/{order_id}", json={"stop_price": str(stop_price)})


def close_position(symbol):
    return _req("DELETE", f"/v2/positions/{symbol}")


def snapshots(symbols):
    out = {}
    for i in range(0, len(symbols), 100):
        out.update(get(f"{DATA}/v2/stocks/snapshots",
                       {"symbols": ",".join(symbols[i:i + 100]), "feed": "iex"}) or {})
    return out
