"""Risk and sizing settings for the trading engine. Change numbers here."""

MAX_PER_POSITION = 5_000      # dollars in any one stock
RISK_PER_TRADE = 250          # dollars lost if the initial stop is hit
MAX_POSITIONS = 10            # open swing positions at once (longs + shorts)
MAX_EXPOSURE = 50_000         # total dollars in engine positions
MAX_NEW_PER_DAY = 4           # new entries per run

STOP_ATR = 1.5                # initial stop distance, in 14-day ATRs
BREAKEVEN_ATR = 1.0           # move stop to entry once up this many ATRs
SCALE_ATR = 1.75              # bank half the position once up this many ATRs
TRAIL_ATR = 1.5               # trailing stop on the remaining half

DAILY_LOSS_LIMIT = -1_500     # no new entries once engine P&L today is below this
EARNINGS_BLACKOUT_DAYS = 3    # no entries within this many trading days of earnings
EARNINGS_EXIT_DAYS = 1        # close swings this many trading days before earnings

MAX_GAP = 0.05                # skip if today's open gapped more than 5%
MAX_SPREAD = 0.002            # skip if bid-ask spread is wider than 0.20%
ENTRY_SLIPPAGE = 0.001        # limit price this far through the quote
FILL_WAIT_SECONDS = 90        # wait this long for entries to fill, then cancel

ORDER_PREFIX = "Q-"           # every engine order id starts with this
