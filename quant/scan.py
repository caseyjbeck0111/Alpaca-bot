"""Nightly scan: score every liquid U.S. stock, write results, print the best.

    python -m quant.scan            # writes out/scores.csv and out/summary.md
"""
import os
import sys
from datetime import date, timedelta

from quant import data, scoring

OUT = "out"


def main(limit=None):
    os.makedirs(OUT, exist_ok=True)
    uni = data.universe()
    symbols = sorted(set(uni.index) | set(scoring.SECTOR_ETFS) | {"SPY"})
    if limit:
        symbols = symbols[:limit] + [s for s in scoring.SECTOR_ETFS + ["SPY"] if s not in symbols[:limit]]
    print(f"Universe: {len(uni):,} tradable symbols; fetching {len(symbols):,}", flush=True)

    start = (date.today() - timedelta(days=130)).isoformat()
    bars = data.daily_bars(symbols, start)
    print(f"Bars: {len(bars):,} rows, last date {bars.date.max().date()}", flush=True)

    df = scoring.score(bars).join(uni[["name", "shortable", "easy_to_borrow"]], how="left")
    df.loc[(df.setup == "WEAK_TREND") & ~df.easy_to_borrow.fillna(False).astype(bool), "setup"] = ""
    df.sort_values("long_score", ascending=False).to_csv(f"{OUT}/scores.csv")

    cols = ["name", "close", "sector_etf", "atr_stretch_50sma", "rs20_vs_sector",
            "green_red_vol_ratio", "range_compression"]
    longs = df[df.setup == "IN_BUY_ZONE"].nlargest(15, "long_score")
    shorts = df[df.setup == "WEAK_TREND"].nlargest(15, "short_score")
    lines = [
        f"# Scan for {bars.date.max().date()}",
        f"Scored {len(df):,} liquid stocks (price >= ${scoring.MIN_PRICE:g}, "
        f"20-day $ volume >= ${scoring.MIN_DOLLAR_VOLUME / 1e6:g}M). "
        f"IN_BUY_ZONE: {(df.setup == 'IN_BUY_ZONE').sum()}, "
        f"WEAK_TREND: {(df.setup == 'WEAK_TREND').sum()}.",
        "", "## Top swing longs (IN_BUY_ZONE)", "",
        longs[["long_score"] + cols].to_markdown(floatfmt=".2f"),
        "", "## Top swing shorts (WEAK_TREND, easy to borrow)", "",
        shorts[["short_score"] + cols].to_markdown(floatfmt=".2f"),
    ]
    summary = "\n".join(lines)
    with open(f"{OUT}/summary.md", "w") as f:
        f.write(summary)
    print(summary)


if __name__ == "__main__":
    main(int(sys.argv[1]) if len(sys.argv) > 1 else None)
