"""Dashboard (GitHub Pages: docs/index.html) and the end-of-day recap email.

The page has two layouts from one file: wide screens get a grid, phones get
collapsible sections. Add ?view=mobile to force the phone layout.
"""
import html
import json
import os
from datetime import datetime

from quant import broker, notify, state, when

DOCS = "docs"


def _money(x):
    return f"${float(x):,.2f}"


def _table(rows, headers):
    head = "".join(f"<th>{h}</th>" for h in headers)
    body = "".join("<tr>" + "".join(f"<td>{c}</td>" for c in r) + "</tr>" for r in rows)
    return f"<table><thead><tr>{head}</tr></thead><tbody>{body or '<tr><td colspan=9>none</td></tr>'}</tbody></table>"


def _sparkline(series, idx, color):
    vals = [row[idx] for row in series]
    if len(vals) < 2:
        return "<p>not enough history yet</p>"
    lo, hi = min(vals), max(vals)
    span = (hi - lo) or 1
    pts = " ".join(f"{i * 600 / (len(vals) - 1):.1f},{120 - (v - lo) / span * 110 - 5:.1f}"
                   for i, v in enumerate(vals))
    return (f'<svg viewBox="0 0 600 120" class="spark"><polyline fill="none" stroke="{color}" '
            f'stroke-width="2" points="{pts}"/></svg>')


def _tv(symbol, i):
    return (f'<div class="tv" id="tv{i}"></div><script src="https://s3.tradingview.com/tv.js"></script>'
            f'<script>new TradingView.widget({{"autosize":true,"symbol":"{html.escape(symbol)}",'
            f'"interval":"15","timezone":"America/New_York","theme":"dark","style":"1",'
            f'"hide_side_toolbar":true,"allow_symbol_change":false,"container_id":"tv{i}"}});</script>')


def build(ctx=None, trades=None, recap=False):
    lg = state.load("ledger", {})
    model = state.load("model", {})
    ledger_series = lg.get("series", [])
    positions = broker.positions()
    acct = broker.account()
    owned = {p["symbol"]: p for p in positions}
    eq_now = float(acct["equity"])
    day = eq_now - float(acct["last_equity"])
    stats = model.get("stats", {})
    trades = state.load("trades", [])

    pos_rows = []
    for sym, p in sorted(owned.items()):
        pos_rows.append([sym, p["side"], p["qty"], _money(p["avg_entry_price"]), _money(p["current_price"]),
                         _money(p["market_value"]), f"{float(p['unrealized_plpc']):+.2%}"])
    score_rows = []
    for b, s in (stats.items() if isinstance(stats, dict) else []):
        score_rows.append([b, s.get("label", ""), s.get("trades", 0), s.get("win_rate", "-"),
                           s.get("profit_factor", "-"), _money(s.get("pnl", 0)) if s.get("trades") else "-",
                           "PROBE 0.25x" if model.get("probe", {}).get(b) else "full"])
    weights = model.get("weights", {})
    radar = [p for p in sorted(owned)][:4] or ["SPY", "QQQ", "IWM", "DIA"]
    recent = [[t["symbol"], t["bucket"], _money(t["pnl"]), t["exit"][:16].replace("T", " ")]
              for t in trades[-15:]][::-1]

    cmp_rows = [["Bot", f"{lg.get('bot_return', 0):+.2%}"], ["SPY", f"{lg.get('spy_return', 0):+.2%}"],
                ["QQQ", f"{lg.get('qqq_return', 0):+.2%}"]] if lg else []

    stamp = when.now().strftime("%a %b %d, %I:%M %p ET")
    sections = [
        ("Account", f"<p class=big>{_money(eq_now)}</p><p>Today: <b class={'up' if day >= 0 else 'down'}>{day:+,.2f}</b></p>"
                    f"<p>Cash: {_money(acct['cash'])}</p>"),
        ("Equity curve, last month", _sparkline(ledger_series, 1, "#6cc") if ledger_series else "<p>No history yet.</p>"),
        ("Bot vs SPY and QQQ (since first day)", _table(cmp_rows, ["", "Return"])),
        ("Open positions", _table(pos_rows, ["Symbol", "Side", "Qty", "Avg", "Last", "Value", "P&L"])),
        ("Strategy scorecard", _table(score_rows, ["Bucket", "Strategy", "Trades", "Win %", "PF", "P&L", "Status"])),
        ("Recent closed trades", _table(recent, ["Symbol", "Bucket", "P&L", "Closed"])),
        ("Pillar weights", _table([[k, f"{v:.0%}"] for k, v in weights.items()], ["Pillar", "Weight"])),
        ("Live charts", "".join(f'<div class=chart>{_tv(s, i)}</div>' for i, s in enumerate(radar))),
    ]
    body = "".join(
        f'<details open><summary>{t}</summary><div class=card>{c}</div></details>' for t, c in sections)

    page = f"""<!doctype html><html><head><meta charset=utf-8>
<meta name=viewport content="width=device-width,initial-scale=1">
<title>Quant workstation</title>
<style>
body{{font-family:-apple-system,system-ui,sans-serif;background:#0d1117;color:#e6edf3;margin:0;padding:16px}}
h1{{font-size:20px;margin:0 0 4px}} .sub{{color:#8b949e;font-size:13px;margin-bottom:14px}}
.grid{{display:grid;grid-template-columns:1fr 1fr;gap:12px;align-items:start}}
details{{background:#161b22;border:1px solid #30363d;border-radius:10px;padding:10px 14px;margin-bottom:12px}}
details.wide{{grid-column:1/-1}}
summary{{font-weight:600;cursor:pointer;font-size:15px}} .card{{margin-top:8px;overflow-x:auto}}
table{{border-collapse:collapse;width:100%;font-size:13px}} th,td{{padding:5px 8px;border-bottom:1px solid #30363d;text-align:left;white-space:nowrap}}
.big{{font-size:28px;margin:4px 0}} .up{{color:#3fb950}} .down{{color:#f85149}}
.spark{{width:100%;height:120px}} .chart{{height:300px;margin-bottom:10px}} .tv{{height:100%}}
.note{{font-size:12px;color:#8b949e}}
@media (max-width:700px){{ .grid{{grid-template-columns:1fr}} }}
</style></head><body>
<h1>Quant workstation</h1>
<div class=sub>Updated {stamp}. Paper account. Not financial advice.</div>
<div class=grid>{body}</div>
<p class=note>To pause or resume new trades, or close everything, use the Control workflow in the GitHub Actions tab.</p>
<script>
if (new URLSearchParams(location.search).get('view') === 'mobile') {{
  document.querySelectorAll('details').forEach(d => d.removeAttribute('open'));
  document.querySelector('.grid').style.gridTemplateColumns = '1fr';
}}
</script></body></html>"""
    os.makedirs(DOCS, exist_ok=True)
    with open(f"{DOCS}/index.html", "w") as f:
        f.write(page)

    if recap:
        text = "\n".join([
            f"End of day recap, {stamp}",
            f"Account: {_money(eq_now)} ({day:+,.2f} today)",
            f"Open positions: {len(owned)}",
            *[f"  {r[0]} {r[1]} {r[2]} @ {r[3]}, P&L {r[6]}" for r in pos_rows],
            "Bot vs benchmarks since start: " + ", ".join(f"{a} {b}" for a, b in cmp_rows),
            "Recent closed trades: " + ("; ".join(f"{r[0]} {r[2]}" for r in recent[:5]) or "none"),
        ])
        notify.email(f"End of day recap {when.now():%b %d}", text)
        notify.summary("## End of day recap\n```\n" + text + "\n```")
    return page
