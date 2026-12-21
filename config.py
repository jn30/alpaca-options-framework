import os
from zoneinfo import ZoneInfo

# ── Secrets: loaded from .env next to this file (gitignored — never commit) ─────
# .env format, one per line:  ALPACA_API_KEY=...  ALPACA_API_SECRET=...  DISCORD_WEBHOOK_URL=...
# Real environment variables take precedence over .env.
def _load_dotenv(path: str = os.path.join(os.path.dirname(os.path.abspath(__file__)), ".env")):
    try:
        with open(path, encoding="utf-8") as f:
            for line in f:
                line = line.strip()
                if line and not line.startswith("#") and "=" in line:
                    k, v = line.split("=", 1)
                    os.environ.setdefault(k.strip(), v.strip().strip('"').strip("'"))
    except OSError:
        pass


_load_dotenv()

# ── API credentials ────────────────────────────────────────────────────────────
ALPACA_API_KEY    = os.environ.get("ALPACA_API_KEY", "YOUR_ALPACA_API_KEY_HERE")
ALPACA_API_SECRET = os.environ.get("ALPACA_API_SECRET", "YOUR_ALPACA_API_SECRET_HERE")
PAPER             = True   # set False only after paper validation passes

# ── Discord: every individual trade is posted here (empty = off) ───────────────
# Treat this URL like a password: anyone who has it can post to your channel.
DISCORD_WEBHOOK_URL = os.environ.get("DISCORD_WEBHOOK_URL", "")

# ── Which strategy runs on this account ────────────────────────────────────────
# "directional" -> main.py          (0DTE momentum calls/puts)
# "condor"      -> condor_paper.py  (one 0DTE SPY iron condor per session)
# Only ONE strategy may run per account: the directional bot closes any option
# position it doesn't track ("ghost sweep") and cancels all open option orders,
# which would tear a condor apart. Each entry point refuses to start unless this
# matches. Override per run without editing the file:  BOT_STRATEGY=directional
#                   "trend"       -> trend_bot.py     (2x S&P 500 above SMA200, else T-bills)
#                   "spreads"     -> spread_bot.py    (Nectar condor + Comb put spread, sized from cash)
STRATEGY          = os.environ.get("BOT_STRATEGY", "spreads").strip().lower()

# Trend bot (trend_bot.py) — pre-registered in backtest/leveraged_trend.py, do not tune
TREND_SIGNAL        = "SPY"     # trend measured on this
TREND_SMA           = 200       # days
TREND_RISK_ON       = "UPRO"    # held while SPY > SMA200 (3x S&P 500). Leverage sweep (calibrated to real
                                # SSO/UPRO): 3x is at/near max end value with the filter in 1988-2026 TR and
                                # 1970-2026 price data; real UPRO+SMA200 2009-2026: 24.2%/yr, max DD -52%.
                                # "SSO" = 2x (the pre-registered primary, GO): 12.5%/yr vs 15.7%/yr for 3x.
TREND_RISK_OFF      = "SGOV"    # held otherwise (0-3 month T-bills)
TREND_MINUTES_BEFORE_CLOSE = 15 # daily check time
TREND_CASH_USE      = 0.98      # share of cash put to work (buffer for notional rounding)
TREND_MIN_TRADE_FRAC = 0.03     # ignore top-ups smaller than this share of equity
TREND_SUBMIT        = True      # False = log decisions only

# Iron-condor settings (used by condor_paper.py; CLI flags override these)
CONDOR_ENTRY_TIME   = "13:00"   # ET
CONDOR_DISTANCE     = 2.0       # short strikes this many $ from spot
CONDOR_WIDTH        = 3.0       # spread width in $
CONDOR_QTY          = 1         # contracts per condor when CONDOR_SIZING = "fixed"
CONDOR_UNDERLYING   = "SPY"     # "SPY" | "SPXW" | "auto" (auto = SPXW once equity >= CONDOR_AUTO_MIN_EQUITY)
CONDOR_AUTO_MIN_EQUITY = 5000   # account equity at which "auto" switches SPY -> SPXW
CONDOR_SPX_SCALE    = 10        # SPXW structure = SPY structure x this (2$/3$ -> 20/30 pts)
CONDOR_SPX_STEP     = 5         # SPXW strike increment
CONDOR_SPX_SHADOW   = True      # while trading SPY, log the SPXW twin's quotes/spreads each day (no orders)
CONDOR_SIZING       = "scaled"  # "scaled" = 1 condor per CONDOR_EQUITY_PER_CONTRACT of equity (min 1) | "fixed" = CONDOR_QTY | "max" = all buying power (ruined a $1000 account in the backtest)
CONDOR_EQUITY_PER_CONTRACT = 3000   # backtest: 1 contract on $1000 = max drawdown -25%; 3 contracts = -98% (ruin)
CONDOR_BP_FRACTION  = 0.95      # share of buying power "max" may use (buffer for fills/rounding)
CONDOR_EXIT         = "close1540"  # "closeHHMM" = bot buys the condor back at that ET time | "expiry" = hold.
                                   # Alpaca paper buys 0DTE short legs back itself at ~15:45 ET (seen 2026-11-02/03),
                                   # so "expiry" is NOT realizable there; close before 15:45 to control the exit.
                                   # Backtest reference for this exit: eod_1545 (-3.48 $/contract, 2024-02..2026-10).
CONDOR_MAX_CONCEDE  = 3         # cents conceded from mid while working the entry
CONDOR_MIN_CREDIT   = 0.25      # skip the session if mid credit is below this
CONDOR_MAX_CREDIT_FRAC = 0.60  # sanity: skip if mid credit exceeds this share of the width (bad quotes)
CONDOR_LOOP         = True      # keep the process running: one condor per trading day, no daily restart
CONDOR_SUBMIT       = True      # False = dry-run (prints the order); True = send real PAPER orders

# Spread bot (spread_bot.py): two SPY books, rules of 2026-11-16 (user spec "Step 5").
# Not backtested in this form; the 2026-11-14 version was NO-GO (backtest/spread_strategies.py).
SPREAD_ENABLED       = ("comb",)   # books that may open NEW positions; open ones are always managed (Nectar off 2026-11-18, on 2026-12-11, off again 2026-12-17 after -4,844 $ on one trade; backtest NO-GO)
SPREAD_BOOKS         = {"nectar": 5000.0, "comb": 5000.0}    # $ per book: 50% each of the new 10,000 $ paper account (user 2026-12-11)
SPREAD_ENTRY_TIME    = "10:00"   # ET, both books (Comb by rule; Nectar by the 2026-11-14 design)
SPREAD_ENTRY_END     = "15:00"   # ET, no new entry after this
SPREAD_OPEN_FRAC     = 0.90      # open at 90% of the mid credit
SPREAD_CLOSE_OVER    = 0.15      # close paying at most 15% over the mid debit
SPREAD_BUYBACK       = {"nectar": 0.75, "comb": 0.50}   # take when the mid debit is this share of the credit or less
SPREAD_DAY_STOP      = 100.0     # a book down this much on the day opens nothing new until the next session
SPREAD_NECTAR_MAX_LOSS = 1000.0  # (5 - credit) x 100 x qty stays inside this
SPREAD_NECTAR_MAX_QTY  = 10
SPREAD_NECTAR_MAX_RISK_FRAC = 0.50  # max loss of one Nectar within this share of the real account, scales with it; replaces the two fixed caps above (user 2026-12-11). None = use the fixed caps
SPREAD_COMB_DELTA    = 0.15      # short put nearest this delta ...
SPREAD_COMB_IV       = 0.18      # ... computed at this implied vol (Black-Scholes, r 4%, q 1.3%)
SPREAD_COMB_WIDTH    = 10.0
SPREAD_COMB_QTY      = None      # None = as many as the free cash covers (user 2026-11-18); spec: 10, all or nothing
SPREAD_COMB_BOOK_FRAC = 0.40
SPREAD_COMB_MAX_RISK_FRAC = 0.50  # max loss of one Comb stays within this share of the real account (user 2026-12-11)
SPREAD_MAX_CREDIT_FRAC = 0.60    # sanity: skip if mid credit exceeds this share of the width (bad quotes)
SPREAD_VIX_OUT       = 0.30      # Comb: close 15:45-16:00 ET once VIX is this far over the close before entry week
SPREAD_COMB_REENTRY  = False     # True = Comb may open again Tuesday-Friday after a close, while VIX is under that line. Off 2026-12-11: one trade a week (the 12-01 re-entry ran 10 days and lost 11,427 $)
SPREAD_COMB_TREND_FIRST = True   # the week's first Comb needs that trend condition too (user 2026-12-21); no VIX condition for it
SPREAD_REENTRY_SMA_DAYS = 50     # ... and SPY's last close is not below its mean of this many closes (user 2026-12-11)
SPREAD_SUBMIT        = True      # False = log decisions only

# Market data logger (data_logger.py): own option-chain history for backtests, sends no orders.
LOGGER_INTERVAL_MIN  = 5         # one snapshot every this many minutes while options trade (divides 60)
LOGGER_EARLY_SESSION = ("07:30", "09:25")   # ET, options morning session (go-live planned 2026-12-04)
LOGGER_AFTER_CLOSE_MIN = 15      # keep recording this long after the close (SPY options trade until 16:15)
LOGGER_MAX_DTE       = 45        # expiries up to this many calendar days out
LOGGER_STRIKE_PCT    = 0.10      # strikes within this share of the SPY price
LOGGER_DB            = os.path.join(os.path.dirname(os.path.abspath(__file__)), "data", "market.db")

# ── Universe ───────────────────────────────────────────────────────────────────
UNDERLYING        = "SPY"

# ── Strike selection (pre-market) ──────────────────────────────────────────────
# Target strike = round(SPY_price + min(ATR_MULT * ATR_5day, MAX_STRIKE_OFFSET)) to nearest STRIKE_STEP
ATR_MULT          = 0.60   # how far OTM to target (calibrate after backtesting)
MAX_STRIKE_OFFSET = 4.50   # hard cap on strike distance — prevents elevated 5-day ATR from
                            # placing strikes so far OTM that SPY never reaches the approach zone
STRIKE_STEP       = 1.00   # SPY strikes are in $0.50 increments
STRIKE_ALTS       = 5      # extra strikes above/below — wide window, never resubscribe

# ── Entry filters ──────────────────────────────────────────────────────────────
ENTRY_START       = "09:45"  # ET — ignore signals before this
ENTRY_END         = "12:00"  # ET — no new entries after noon (afternoons net -$514/47 trades in Jul; edge concentrates AM). Was 14:30.
TIME_STOP         = "15:25"  # ET — force-close all positions

OPTION_MIN_PRICE  = 0.20   # min price — filters deeply OTM lottery tickets
OPTION_MAX_PRICE  = 10.00  # max price

# Momentum thresholds
MIN_CONSEC_BARS   = 3      # consecutive green (or red) 1-min bars required
ROC_THRESHOLD     = 0.0003 # 5-bar rate-of-change minimum
ATR5_MIN_ENTRY    = 0.20   # min 5-bar ATR at entry — blocks low-vol theta-bleed setups

# Strike proximity zones
ACTIVATION_PCT    = 0.003  # within 0.3% of strike → "activation" zone (~$2.20 at SPY $740)
APPROACH_PCT      = 0.007  # within 0.7% → "approach" zone (~$5.20 at SPY $740)

# Proxy delta — disabled: delta only updates on 1-min bar ticks so stays 0 between
# bars and blocks all entries. Momentum + zone filters are sufficient gatekeepers.
PROXY_DELTA_MIN   = 0.0    # 0.0 = disabled (was 0.03)
REQUIRE_DELTA_RISING = False

# ── Risk & sizing ──────────────────────────────────────────────────────────────
MAX_RISK_PER_TRADE = 150.00   # dollars at risk per trade (stop loss basis)
MAX_DAILY_LOSS     = 300.00   # hard daily loss limit — bot shuts down entries
# Dynamic sizing: when True, the three limits below scale with start-of-day account
# equity (read from Alpaca at startup) instead of the fixed dollar values above, and
# position size is also capped by options buying power. The fixed-dollar values stay
# as the fallback if the account can't be read, and are what the backtest uses.
DYNAMIC_RISK         = True
MAX_RISK_PCT         = 0.05    # risk per trade (stop-loss basis) as a fraction of equity
MAX_DAILY_LOSS_PCT   = 0.10    # daily loss lock
PROFIT_TARGET_PCT    = 0.04    # daily profit-target lock ("keep the money")
MAX_TRADES_PER_DAY = 999      # effectively unlimited during paper/data collection
TRADE_COOLDOWN_BARS = 3       # 1-min bars to wait after a trade closes before re-entering

# Daily profit target — once realized daily P&L reaches this, stop NEW entries
# for the session ("keep the money"). 0 disables. Open positions still exit normally.
PROFIT_TARGET      = 125.00
# Back-to-back win lock — after this many consecutive winning trades (realized
# P&L > 0), stop NEW entries for the session. Any loss resets the streak. 0 disables.
CONSEC_WIN_STOP    = 3

# ── Bracket order exit levels ──────────────────────────────────────────────────
STOP_MULT          = 0.50   # hard stop:          exit if price falls to 50% of entry
TP_MULT            = 1.50   # take-profit:        exit at 50% gain (1.5× entry)

# Peak trailing stop — locks in recoveries
# Activates once the option has gained PEAK_TRAIL_ACTIVATE above entry.
# From that point, trails at PEAK_TRAIL_PCT × the highest mid seen.
# Example: entry=$0.96, peak=$1.15 → trail fires at $1.012 (near BE)
PEAK_TRAIL_ACTIVATE = 1.20  # trail arm: option must reach 20% gain before trail is active
PEAK_TRAIL_PCT      = 0.88  # trail stop: exit if mid falls to 88% of peak

# ── SPY-level stop ────────────────────────────────────────────────────────────
# Fires on bar close if SPY has closed SPY_STOP_ATR_MULT × atr5_at_entry dollars
# past the entry SPY price against the position (call: SPY falls, put: SPY rises).
# Buffer scales with intrabar volatility at entry — tighter when market is calm,
# wider when choppy — avoiding the whipsaw false-stops a fixed dollar amount causes.
# SPY_STOP_FLOOR is the minimum buffer regardless of atr5 (guards against
# near-zero early-session atr5 before enough bars have accumulated).
SPY_STOP_ATR_MULT  = 0.75  # buffer = 0.75 × atr5 at entry time
SPY_STOP_FLOOR     = 0.10  # minimum buffer in dollars

# ── Polling ────────────────────────────────────────────────────────────────────
SNAPSHOT_POLL_SEC  = 30    # how often to poll REST snapshot for proxy-delta calc

# ── Misc ───────────────────────────────────────────────────────────────────────
ET                 = ZoneInfo("America/New_York")
LOG_DIR            = "logs"
