"""Entry point for every job.

    python -m quant.run session     # guard every minute, entries every 5 minutes
    python -m quant.run morning     # 8:45am briefing email
    python -m quant.run recap       # 4:15pm P&L recap and dashboard
    python -m quant.run nightly     # scan, grade, learn, ledger, dashboard
    python -m quant.run flatten     # close every engine position now
    python -m quant.run preview     # read-only snapshot of what would happen

Add --trade to any job that places orders (the scheduled jobs always do).
"""
import os
import sys
import time

from quant import broker, config, entries, guard, learn, macro, notify, report, state, when
from quant.context import Context

JOB = sys.argv[1] if len(sys.argv) > 1 else "preview"
TRADE = "--trade" in sys.argv or JOB in ("session", "session-am", "session-pm", "flatten")

# New York time each scheduled job is meant to start. GitHub caps a job at 6 hours,
# so the trading day runs as two back-to-back sessions.
SCHEDULED = {"session-am": "09:20", "session-pm": "12:50", "morning": "08:45",
             "recap": "16:15", "nightly": "19:15"}
SESSION_END = {"session-am": "12:55", "session-pm": "16:10"}


def session(until="16:10"):
    """Every minute: guard positions. Every 5 minutes: entry scan. Stops at `until` ET."""
    ctx = Context(TRADE)
    if not broker.clock()["is_open"]:
        return ctx.log("Market closed.")
    ctx.load()
    hh, mm = until.split(":")
    end = when.now().replace(hour=int(hh), minute=int(mm), second=0, microsecond=0)
    start, tick = time.time(), 0
    while True:
        try:
            ctx.autopilot = state.autopilot()      # live switch: read from GitHub each minute
            ctx.refresh()
            guard.run(ctx)
            if tick % 5 == 0:
                entries.run(ctx)
        except Exception as e:                     # a transient API error must not end protection
            ctx.log(f"loop error, retrying next minute: {e}")
        tick += 1
        if when.now() >= end or not ctx.trade:
            break
        time.sleep(60 - ((time.time() - start) % 60))   # keep to whole minutes
    ctx.log(f"Session end. {ctx.actions} action(s).")
    learn.record_day(ctx)
    write_log(ctx, "session")


def morning():
    ctx = Context(False)
    ctx.load()
    gaps = []
    snaps = broker.snapshots(list(ctx.scores.nlargest(300, "dollar_volume_20d").index))
    for sym, s in snaps.items():
        if s.get("dailyBar") and s.get("prevDailyBar"):
            g = s["dailyBar"]["o"] / s["prevDailyBar"]["c"] - 1
            if abs(g) >= config.GAP_ALERT:
                gaps.append(f"{sym} {g:+.1%}")
    top = ctx.scores[ctx.scores.setup == "IN_BUY_ZONE"].nlargest(5, "long_score").index.tolist()
    shorts = ctx.scores[ctx.scores.setup == "WEAK_TREND"].nlargest(5, "short_score").index.tolist()
    body = "\n".join([
        f"Good morning. Scan date {ctx.scores.index.name or 'latest'}.",
        f"Macro: {'; '.join(ctx.weather['notes'])}",
        f"Macro event today: {'yes' if macro.is_macro_day() else 'no'}",
        f"Pre-market gaps of {config.GAP_ALERT:.1%}+: {', '.join(gaps[:20]) or 'none'}",
        f"Top long setups: {', '.join(top) or 'none'}",
        f"Top short setups: {', '.join(shorts) or 'none'}",
        f"Earnings data: {'missing - entries blocked' if ctx.earnings is None else 'ok'}",
    ])
    notify.email("Morning briefing", body)
    notify.summary("## Morning briefing\n```\n" + body + "\n```")
    write_log(ctx, "morning")


def recap():
    ctx = Context(False)
    ctx.refresh()
    report.build(ctx, recap=True)
    write_log(ctx, "recap")


def nightly():
    ctx = Context(False)
    ctx.load()
    trades = learn.run(ctx)
    report.build(ctx, trades)
    write_log(ctx, "nightly")


def flatten():
    ctx = Context(TRADE)
    ctx.refresh()
    for sym in list(ctx.positions):
        ctx.exit(sym, abs(int(float(ctx.positions[sym]["qty"]))), "flatten requested")
    ctx.log(f"Flatten done. {ctx.actions} action(s).")
    write_log(ctx, "flatten")


def preview():
    ctx = Context(False)
    ctx.autopilot = state.autopilot()
    ctx.load()
    ctx.refresh()
    guard.run(ctx)
    entries.run(ctx)
    write_log(ctx, "preview")


def due(job):
    """Scheduled crons cover both daylight and standard time; run only the right one."""
    if not os.environ.get("CRON_SCHEDULE"):
        return True                                  # started by hand
    if job not in ("session-am", "session-pm") and when.now().weekday() >= 5:
        return False
    return when.intended(SCHEDULED[job])


def write_log(ctx, name):
    os.makedirs("out", exist_ok=True)
    text = "\n".join(ctx.lines)
    with open(f"out/{name}.md", "w") as f:
        f.write(f"```\n{text}\n```\n")
    notify.summary(f"## {name}\n```\n{text}\n```")


if __name__ == "__main__":
    if JOB in SCHEDULED and not due(JOB):
        print(f"{JOB}: not this cron's time (daylight-saving twin); skipping")
    elif JOB in SESSION_END:
        session(SESSION_END[JOB])
    else:
        {"session": session, "morning": morning, "recap": recap, "nightly": nightly,
         "flatten": flatten, "preview": preview}[JOB]()
