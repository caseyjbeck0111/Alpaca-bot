"""Four-pillar scoring.

For every stock, from daily bars:
  1. Trend stretch      (close - 50-day SMA) / 14-day ATR
  2. Relative strength  20-day return minus its sector ETF's 20-day return
  3. Volume pressure    up-day volume / down-day volume over 20 days
  4. Compression        5-day ATR / 20-day ATR (lower = tighter range)

Each pillar becomes a 0-100 score, separately for longs and shorts, and the
composite is their weighted average. Sector = the sector ETF whose daily
returns the stock tracked most closely over the last 60 days.
"""
import numpy as np
import pandas as pd

from quant import config

SECTOR_ETFS = ["XLK", "XLF", "XLE", "XLV", "XLI", "XLY", "XLP", "XLU", "XLB", "XLRE", "XLC"]
DEFAULT_WEIGHTS = {"stretch": 0.25, "rs": 0.25, "volume": 0.25, "compression": 0.25}

MIN_PRICE = 5.0
MIN_DOLLAR_VOLUME = 5_000_000   # 20-day average, to skip illiquid names
ENTRY_SCORE = config.ENTRY_SCORE


def _wide(bars, field):
    return bars.pivot(index="date", columns="symbol", values=field).sort_index()


def _atr(high, low, close, n):
    prev = close.shift(1)
    tr = np.maximum(high - low, np.maximum((high - prev).abs(), (low - prev).abs()))
    return tr.rolling(n).mean()


def _pct_rank(s):
    return s.rank(pct=True) * 100


def _peak(x, center, width):
    """100 at `center`, falling linearly to 0 at center +/- width."""
    return (100 * (1 - (x - center).abs() / width)).clip(lower=0)


def assign_sectors(close, symbols):
    rets = close.pct_change().iloc[-60:]
    etfs = [e for e in SECTOR_ETFS if e in rets]
    corr = pd.DataFrame({e: rets[symbols].corrwith(rets[e]) for e in etfs})
    return corr.idxmax(axis=1).fillna("SPY"), corr.max(axis=1)


def score(bars, weights=None):
    w = {**DEFAULT_WEIGHTS, **(weights or {})}
    o, h, l, c, v = (_wide(bars, f) for f in ["open", "high", "low", "close", "volume"])
    c = c.ffill(limit=3)

    last = c.iloc[-1]
    sma50 = c.rolling(50).mean()
    atr14 = _atr(h, l, c, 14)
    stretch = (last - sma50.iloc[-1]) / atr14.iloc[-1]
    sma_slope = sma50.iloc[-1] / sma50.iloc[-11] - 1

    ret20 = last / c.iloc[-21] - 1
    up = (c.diff() > 0).iloc[-20:]
    vol20 = v.iloc[-20:]
    up_vol = vol20.where(up).sum()
    down_vol = vol20.where(~up).sum()
    vol_ratio = up_vol / down_vol.replace(0, np.nan)
    compression = _atr(h, l, c, 5).iloc[-1] / _atr(h, l, c, 20).iloc[-1]
    dollar_vol = (c * v).iloc[-20:].mean()
    gap = (o.iloc[-1] / c.iloc[-2] - 1).abs()

    df = pd.DataFrame({
        "close": last, "sma50": sma50.iloc[-1], "atr14": atr14.iloc[-1],
        "atr_stretch_50sma": stretch, "sma50_slope_10d": sma_slope, "ret20": ret20,
        "green_red_vol_ratio": vol_ratio, "range_compression": compression,
        "dollar_volume_20d": dollar_vol, "last_gap": gap,
    })
    df = df[(df.close >= MIN_PRICE) & (df.dollar_volume_20d >= MIN_DOLLAR_VOLUME)]
    df = df.dropna(subset=["atr_stretch_50sma", "ret20", "green_red_vol_ratio", "range_compression"])
    df = df[~df.index.isin(SECTOR_ETFS + ["SPY", "QQQ", "VIXY", "VIXM"])]

    sector, fit = assign_sectors(c, list(df.index))
    df["sector_etf"], df["sector_fit"] = sector, fit
    sector_ret = df.sector_etf.map(lambda e: ret20.get(e, ret20.get("SPY", 0)))
    df["rs20_vs_sector"] = df.ret20 - sector_ret

    # pillar scores, 0-100
    tight = _pct_rank(-df.range_compression)
    long_p = pd.DataFrame({
        "stretch": _peak(df.atr_stretch_50sma, 1.0, 2.0),   # pullback, not overextended
        "rs": _pct_rank(df.rs20_vs_sector),
        "volume": _pct_rank(df.green_red_vol_ratio),
        "compression": tight,
    })
    short_p = pd.DataFrame({
        "stretch": _peak(df.atr_stretch_50sma, -1.0, 2.0),
        "rs": _pct_rank(-df.rs20_vs_sector),
        "volume": _pct_rank(-df.green_red_vol_ratio),
        "compression": tight,
    })
    for k in long_p:
        df[f"pl_{k}"], df[f"ps_{k}"] = long_p[k], short_p[k]
    df["long_score"] = sum(long_p[k] * w[k] for k in w) / sum(w.values())
    df["short_score"] = sum(short_p[k] * w[k] for k in w) / sum(w.values())

    uptrend = (df.close > df.sma50) & (df.sma50_slope_10d > 0)
    downtrend = (df.close < df.sma50) & (df.sma50_slope_10d < 0)
    df["setup"] = ""
    df.loc[uptrend & (df.long_score >= ENTRY_SCORE), "setup"] = "IN_BUY_ZONE"
    df.loc[downtrend & (df.short_score >= ENTRY_SCORE), "setup"] = "WEAK_TREND"
    return df.round(4)
