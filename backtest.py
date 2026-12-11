"""Replay the strategy on past prices and compare with simply holding SPY."""
import pandas as pd

from strategy import HOLDINGS, MAX_PER_POSITION, UNIVERSE, daily_closes, pick

START_DATA = "2018-01-01"
COST = 0.0005  # assume 0.05% lost to spreads on each trade

closes = daily_closes(UNIVERSE, START_DATA).ffill()
dates = closes.index
first = dates.searchsorted(pd.Timestamp("2019-01-01"))

capital = HOLDINGS * MAX_PER_POSITION
cash, shares = capital, {}
equity, trades = [], 0
for i in range(first, len(dates)):
    today = closes.iloc[: i + 1]
    px = today.iloc[-1]
    # rebalance on the first trading day of each week
    if i == first or dates[i].isocalendar().week != dates[i - 1].isocalendar().week:
        target = pick(today)
        for s in list(shares):
            if s not in target:
                cash += shares.pop(s) * px[s] * (1 - COST)
                trades += 1
        for s in target:
            if s not in shares:
                n = int(min(MAX_PER_POSITION, cash) // px[s])
                if n:
                    shares[s] = n
                    cash -= n * px[s] * (1 + COST)
                    trades += 1
    equity.append(cash + sum(n * px[s] for s, n in shares.items()))

eq = pd.Series(equity, index=dates[first:])
spy = closes["SPY"].iloc[first:]
spy = capital * spy / spy.iloc[0]


def stats(name, s):
    years = (s.index[-1] - s.index[0]).days / 365.25
    total = s.iloc[-1] / s.iloc[0] - 1
    cagr = (s.iloc[-1] / s.iloc[0]) ** (1 / years) - 1
    dd = (s / s.cummax() - 1).min()
    yearly = s.resample("YE").last().pct_change()
    yearly.iloc[0] = s.resample("YE").last().iloc[0] / s.iloc[0] - 1
    print(f"{name:<22} end ${s.iloc[-1]:>9,.0f}  total {total:>6.1%}  "
          f"per year {cagr:>5.1%}  worst drop {dd:>6.1%}")
    return yearly


print(f"Start {eq.index[0].date()}  end {eq.index[-1].date()}  "
      f"starting money ${capital:,.0f}\n")
a = stats("Momentum bot", eq)
b = stats("Just hold SPY", spy)
print(f"\nTrades: {trades}\n\nYear by year:")
print(pd.DataFrame({"bot": a, "SPY": b}).map(lambda v: f"{v:6.1%}")
      .set_axis([d.year for d in a.index]).to_string())

