"""Every tunable number in the system lives here."""
from datetime import date

# ---------------------------------------------------------------- buckets
# Six strategy playbooks. Order ids carry the bucket: Q-<kind>-<bucket>-<id>
BUCKETS = {
    "SWL": "Swing long (IN_BUY_ZONE)",
    "SWS": "Swing short (WEAK_TREND)",
    "WNL": "Intraday momentum long (WIDENET_LONG)",
    "WNS": "Intraday momentum short (WIDENET_SHORT)",
    "CALL": "Directional call options",
    "PUT": "Directional put options",
}
ORDER_PREFIX = "Q-"

# ------------------------------------------------------------- portfolio
MAX_EXPOSURE = 60_000          # total dollars in engine stock positions
DAILY_LOSS_LIMIT = -1_500      # engine P&L today below this: no new entries
ENTRY_SCORE = 72               # composite score needed for a swing setup

# ---------------------------------------------------------- swing trades
SW_MAX_PER_POSITION = 5_000
SW_RISK_PER_TRADE = 250        # dollars lost if the initial stop is hit
SW_MAX_POSITIONS = 8
SW_MAX_NEW_PER_DAY = 4
SW_STOP_ATR = 1.5
SW_ENTRY_WINDOW = ("09:45", "15:30")

# ------------------------------------------------- intraday momentum (WIDENET)
WN_MAX_PER_POSITION = 5_000
WN_RISK_PER_TRADE = 150
WN_MAX_POSITIONS = 3
WN_STOP_ATR = 0.75             # daily ATRs; intraday trades use tighter stops
WN_MIN_MOVE, WN_MAX_MOVE = 0.03, 0.15   # today's % move must be in this range
WN_MIN_RVOL = 1.5              # today's volume pace vs 20-day average
WN_NEAR_HIGH = 0.01            # within 1% of the day's high (low for shorts)
WN_ENTRY_WINDOW = ("09:45", "14:30")

# ---------------------------------------------------------------- options
OPT_BUDGET_PER_TRADE = 1_000   # premium paid per options trade
OPT_MAX_POSITIONS = 3
OPT_DTE = (21, 45)             # days to expiration when bought
OPT_MIN_OPEN_INTEREST = 500
OPT_MAX_IV_RANK = 65           # skip if implied volatility is in the top 35%
OPT_MIN_RVOL = 0.70            # first-hour volume pace
OPT_MAX_SPREAD = 0.10          # bid-ask as a fraction of mid
OPT_TAKE_PROFIT = 0.50         # close at +50%
OPT_STOP_LOSS = -0.35          # close at -35%
OPT_EXIT_DTE = 7               # close at 7 days to expiration or less
OPT_ENTRY_WINDOW = ("10:30", "15:00")

# ------------------------------------------------------ position management
BREAKEVEN_ATR = 1.0            # stop to entry once up this many ATRs
SCALE_ATR = 1.75               # sell half once up this many ATRs (qty >= 2)
TRAIL_ATR = 1.5                # native trailing stop on the remaining half
CHASE_AFTER_MIN = 12           # unfilled entry: step the limit once...
CHASE_ATR = 0.10               # ...by this many ATRs, if still beyond VWAP
CANCEL_AFTER_MIN = 30          # then cancel
INTRADAY_FLATTEN = "15:50"     # close WIDENET and pre-earnings trades
FRIDAY_CUT = "15:45"           # Friday: close losing swing trades
EARNINGS_BLACKOUT_DAYS = 3
EARNINGS_EXIT_DAYS = 1         # close at 3:50pm if earnings within 1 trading day

# ------------------------------------------------------------ entry checks
MAX_GAP = 0.05
MAX_SPREAD = 0.002
ENTRY_SLIPPAGE = 0.001

# ------------------------------------------------------------ news shield
NEWS_WORDS = ["offering", "dilution", "subpoena", "recall", "guidance cut",
              "cuts guidance", "lowers guidance", "investigation", "downgrade",
              "fraud", "delisting", "bankruptcy", "sec charges", "halted"]
NEWS_STOP_ATR = 0.50

# ------------------------------------------------------- market weather
BREADTH_WEAK = 0.40            # under 40% of stocks above 50-day avg: 0.75x
VOL_STRESS = 1.05              # VIXY/VIXM ratio 5% above its 20-day avg: 0.7x
DRAWDOWN_LIMIT = 0.03          # equity >3% below 20-day high: 0.65x
DRAWDOWN_MULT = 0.65
MACRO_DAY_MULT = 0.5
# Fed decision days. Jobs reports are the first Friday of each month (automatic).
# CPI days are not on a fixed rule: add them here as they are announced.
FOMC_DAYS = [date(2026, d[0], d[1]) for d in
             [(1, 28), (3, 18), (4, 29), (6, 17), (7, 29), (9, 16), (10, 28), (12, 9)]]
CPI_DAYS = []

# ---------------------------------------------------------- self-learning
PROBE_WINDOW = 15              # rolling trades per bucket
PROBE_PF_LOW = 0.85            # profit factor below this: probe mode
PROBE_PF_HIGH = 1.10           # back to full size above this
PROBE_MULT = 0.25
CALIBRATE_MIN_TRADES = 25      # closed swing trades before re-weighting pillars
IC_DAYS = 40                   # market-action window for pillar weights

# ---------------------------------------------------------------- alerts
GAP_ALERT = 0.025              # morning briefing flags gaps this big
