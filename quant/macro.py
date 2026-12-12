"""Market weather: one size multiplier per direction, from five readings."""
from datetime import date

import numpy as np

from quant import config


def is_macro_day(d=None):
    d = d or date.today()
    first_friday = d.weekday() == 4 and d.day <= 7
    return first_friday or d in config.FOMC_DAYS or d in config.CPI_DAYS


def weather(closes, breadth, equity_history=None, today=None):
    """Returns {"long": x, "short": y, "notes": [...]} size multipliers."""
    notes, base = [], 1.0
    spy = closes["SPY"].dropna()
    bull = spy.iloc[-1] > spy.iloc[-50:].mean()
    long_m, short_m = (1.0, 0.5) if bull else (0.5, 1.0)
    notes.append(f"SPY {'above' if bull else 'below'} 50-day avg: longs {long_m}x, shorts {short_m}x")

    if breadth is not None and breadth < config.BREADTH_WEAK:
        base *= 0.75
        notes.append(f"breadth weak ({breadth:.0%} of stocks above 50-day avg): 0.75x")
    elif breadth is not None:
        notes.append(f"breadth {breadth:.0%} above 50-day avg")

    if "VIXY" in closes and "VIXM" in closes:
        ratio = (closes["VIXY"] / closes["VIXM"]).dropna()
        if len(ratio) >= 20 and ratio.iloc[-1] > ratio.iloc[-20:].mean() * config.VOL_STRESS:
            base *= 0.7
            notes.append("volatility stress (VIXY/VIXM rising): 0.7x")

    if equity_history:
        eq = [e for e in equity_history if e]
        if len(eq) >= 2:
            peak = max(eq[-20:])
            dd = 1 - eq[-1] / peak
            if dd > config.DRAWDOWN_LIMIT:
                base *= config.DRAWDOWN_MULT
                notes.append(f"account {dd:.1%} below 20-day high: {config.DRAWDOWN_MULT}x")

    if is_macro_day(today):
        base *= config.MACRO_DAY_MULT
        notes.append(f"macro event day (Fed/CPI/jobs): {config.MACRO_DAY_MULT}x")

    return {"long": round(long_m * base, 3), "short": round(short_m * base, 3), "notes": notes}


def breadth(scores):
    s = scores.dropna(subset=["close", "sma50"])
    return float(np.mean(s.close > s.sma50)) if len(s) else None
