#!/usr/bin/env python3
"""
Market data logger: builds our own history for backtests.

Every LOGGER_INTERVAL_MIN minutes on trading days, during the options morning
session (LOGGER_EARLY_SESSION) and from the open until LOGGER_AFTER_CLOSE_MIN
after the close, it stores in one SQLite file (config.LOGGER_DB):

    underlying_snapshots  SPY trade, bid/ask, minute bar, day bar, previous close
    option_snapshots      per contract: bid/ask + sizes, last trade, IV, greeks
    option_chain (view)   option_snapshots joined with expiry / right / strike

for all expiries up to LOGGER_MAX_DTE days and strikes within
LOGGER_STRIKE_PCT of SPY. Times are UTC ('YYYY-MM-DDTHH:MM:SSZ'). Values Alpaca
does not deliver (often IV and greeks) are NULL. Without an options data
subscription the quotes come from Alpaca's "indicative" feed, not from OPRA.

Read-only: it never sends an order. It runs as its own process, so a failure
here cannot disturb the trading bot. Nothing is recorded while the PC is off.

    python data_logger.py            # loop forever
    python data_logger.py --once     # one snapshot now (only inside the recorded hours)
    python data_logger.py --status   # what is in the database
"""
from __future__ import annotations

import argparse
import datetime as dt
import logging
import os
import socket
import sqlite3
import sys
import time
from typing import Optional

from alpaca.data.enums import DataFeed
from alpaca.data.historical import StockHistoricalDataClient
from alpaca.data.historical.option import OptionHistoricalDataClient
from alpaca.data.requests import OptionChainRequest, StockSnapshotRequest
from alpaca.trading.client import TradingClient

import config
from notifier import notify
from spread_bot import session

logger = logging.getLogger("data_logger")

ET = config.ET
LOCK_PORT = 47322          # one logger per PC (the trading bots use 47321)
_LOCK = None
FAILS_BEFORE_ALARM = 3

SCHEMA = """
CREATE TABLE IF NOT EXISTS underlying_snapshots (
    slot TEXT NOT NULL, symbol TEXT NOT NULL, taken_at TEXT NOT NULL,
    price REAL, bid REAL, ask REAL,
    minute_open REAL, minute_high REAL, minute_low REAL, minute_close REAL, minute_volume REAL,
    day_open REAL, day_high REAL, day_low REAL, day_close REAL, day_volume REAL,
    prev_close REAL,
    PRIMARY KEY (slot, symbol)
);
CREATE TABLE IF NOT EXISTS contracts (
    id INTEGER PRIMARY KEY, symbol TEXT NOT NULL UNIQUE, underlying TEXT NOT NULL,
    expiry TEXT NOT NULL, "right" TEXT NOT NULL, strike REAL NOT NULL
);
CREATE INDEX IF NOT EXISTS contracts_expiry ON contracts (underlying, expiry, "right", strike);
CREATE TABLE IF NOT EXISTS option_snapshots (
    slot TEXT NOT NULL, contract_id INTEGER NOT NULL REFERENCES contracts (id), taken_at TEXT NOT NULL,
    bid REAL, ask REAL, bid_size REAL, ask_size REAL, quote_at TEXT,
    last REAL, last_size REAL, last_at TEXT,
    iv REAL, delta REAL, gamma REAL, theta REAL, vega REAL, rho REAL,
    PRIMARY KEY (slot, contract_id)
) WITHOUT ROWID;
CREATE VIEW IF NOT EXISTS option_chain AS
    SELECT s.*, c.symbol, c.underlying, c.expiry, c."right", c.strike
    FROM option_snapshots s JOIN contracts c ON c.id = s.contract_id;
"""


def connect(path: str) -> sqlite3.Connection:
    os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
    con = sqlite3.connect(path, timeout=30)
    con.row_factory = sqlite3.Row
    con.execute("PRAGMA journal_mode=WAL")      # backtests may read while the logger writes
    con.executescript(SCHEMA)
    return con


def utc(t: Optional[dt.datetime]) -> Optional[str]:
    return None if t is None else t.astimezone(dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def slot_of(now: dt.datetime, minutes: int) -> dt.datetime:
    """`now` rounded down to the recording interval."""
    return now.replace(minute=now.minute - now.minute % minutes, second=0, microsecond=0)


def recording(now: dt.datetime, open_t: dt.time, close_t: dt.time) -> bool:
    """Is `now` (a trading day) inside the morning session, or between the open
    and LOGGER_AFTER_CLOSE_MIN after the (possibly early) close?"""
    early_from, early_to = (dt.time.fromisoformat(t) for t in config.LOGGER_EARLY_SESSION)
    end = (dt.datetime.combine(now.date(), close_t) + dt.timedelta(minutes=config.LOGGER_AFTER_CLOSE_MIN)).time()
    return early_from <= now.time() < early_to or open_t <= now.time() < end


def _underlying_row(slot: str, taken: str, symbol: str, snap) -> tuple:
    trade, quote = snap.latest_trade, snap.latest_quote
    m, d, p = snap.minute_bar, snap.daily_bar, snap.previous_daily_bar

    def bar(b):
        return (None,) * 5 if b is None else (b.open, b.high, b.low, b.close, b.volume)

    return (slot, symbol, taken, trade.price,
            None if quote is None else quote.bid_price, None if quote is None else quote.ask_price,
            *bar(m), *bar(d), None if p is None else p.close)


def _option_row(slot: str, contract_id: int, taken: str, snap) -> tuple:
    q, t, g = snap.latest_quote, snap.latest_trade, snap.greeks
    quote = (None,) * 5 if q is None else (q.bid_price, q.ask_price, q.bid_size, q.ask_size, utc(q.timestamp))
    trade = (None,) * 3 if t is None else (t.price, t.size, utc(t.timestamp))
    greeks = (None,) * 5 if g is None else (g.delta, g.gamma, g.theta, g.vega, g.rho)
    return (slot, contract_id, taken, *quote, *trade, snap.implied_volatility, *greeks)


def _contract_id(db: sqlite3.Connection, symbol: str, underlying: str) -> int:
    """Row id of an OCC symbol (root + YYMMDD + C/P + strike*1000), created on first sight."""
    expiry = dt.datetime.strptime(symbol[-15:-9], "%y%m%d").date().isoformat()
    db.execute('INSERT OR IGNORE INTO contracts (symbol, underlying, expiry, "right", strike) '
               "VALUES (?, ?, ?, ?, ?)", (symbol, underlying, expiry, symbol[-9], int(symbol[-8:]) / 1000.0))
    return db.execute("SELECT id FROM contracts WHERE symbol = ?", (symbol,)).fetchone()[0]


def _insert(db: sqlite3.Connection, table: str, rows: list[tuple]) -> None:
    db.executemany(f"INSERT OR REPLACE INTO {table} VALUES ({', '.join('?' * len(rows[0]))})", rows)


def tick(now: dt.datetime, stock, opt, trading, db: sqlite3.Connection) -> Optional[int]:
    """Record the current slot if it is inside the recorded hours and not stored yet.
    Returns the number of contracts stored, or None if there was nothing to do.
    All or nothing: a failed fetch stores nothing, so the next call retries."""
    today = now.date()
    slot = utc(slot_of(now, config.LOGGER_INTERVAL_MIN))
    symbol = config.UNDERLYING
    if db.execute("SELECT 1 FROM underlying_snapshots WHERE slot = ? AND symbol = ?",
                  (slot, symbol)).fetchone():
        return None
    ses = session(trading, today)
    if ses is None or not recording(now, ses[0], ses[1]):
        return None

    under = stock.get_stock_snapshot(
        StockSnapshotRequest(symbol_or_symbols=symbol, feed=DataFeed.IEX))[symbol]
    spot = float(under.latest_trade.price)
    chain = opt.get_option_chain(OptionChainRequest(
        underlying_symbol=symbol,
        expiration_date_gte=today, expiration_date_lte=today + dt.timedelta(days=config.LOGGER_MAX_DTE),
        strike_price_gte=round(spot * (1 - config.LOGGER_STRIKE_PCT)),
        strike_price_lte=round(spot * (1 + config.LOGGER_STRIKE_PCT))))
    if not chain:
        raise RuntimeError(f"empty option chain for {symbol} at {spot:.2f}")
    taken = utc(now)

    with db:                                   # one transaction
        _insert(db, "underlying_snapshots", [_underlying_row(slot, taken, symbol, under)])
        _insert(db, "option_snapshots",
                [_option_row(slot, _contract_id(db, sym, symbol), taken, snap) for sym, snap in chain.items()])
    return len(chain)


class Alarm:
    """One message after FAILS_BEFORE_ALARM failures in a row, one on recovery."""

    def __init__(self, send):
        self.send, self.fails = send, 0

    def failed(self, exc: Exception) -> None:
        self.fails += 1
        if self.fails == FAILS_BEFORE_ALARM:
            self.send(f"🚨 **Daten-Logger** zeichnet nicht auf: `{type(exc).__name__}: {str(exc)[:300]}`")

    def succeeded(self) -> None:
        if self.fails >= FAILS_BEFORE_ALARM:
            self.send("✅ **Daten-Logger** zeichnet wieder auf.")
        self.fails = 0


def status(db: sqlite3.Connection, path: str) -> str:
    u = db.execute("SELECT COUNT(*) AS n, MIN(slot) AS a, MAX(slot) AS b, "
                   "COUNT(DISTINCT substr(slot, 1, 10)) AS days FROM underlying_snapshots").fetchone()
    if not u["n"]:
        return f"{path}: no snapshots yet"
    o = db.execute("SELECT COUNT(*) AS n, COUNT(iv) AS iv, COUNT(delta) AS delta "
                   "FROM option_snapshots WHERE slot = ?", (u["b"],)).fetchone()
    size = sum(os.path.getsize(p) for p in (path, path + "-wal") if os.path.exists(p))
    return (f"{path}: {size / 1e6:.1f} MB\n"
            f"{u['n']} snapshots on {u['days']} day(s), {u['a']} .. {u['b']}\n"
            f"latest: {o['n']} contracts, {o['iv']} with IV, {o['delta']} with greeks")


def take_lock() -> bool:
    global _LOCK                       # keep the socket open for the process lifetime
    _LOCK = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    try:
        _LOCK.bind(("127.0.0.1", LOCK_PORT))
    except OSError:
        return False
    return True


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--once", action="store_true", help="one snapshot now, then exit")
    ap.add_argument("--status", action="store_true", help="show what is in the database, then exit")
    args = ap.parse_args()
    os.makedirs(config.LOG_DIR, exist_ok=True)
    logging.basicConfig(level=logging.INFO, format="%(asctime)s [%(levelname)s] %(message)s",
                        handlers=[logging.StreamHandler(sys.stdout),
                                  logging.FileHandler(os.path.join(config.LOG_DIR, "data_logger.log"),
                                                      encoding="utf-8")])
    db = connect(config.LOGGER_DB)
    if args.status:
        print(status(db, config.LOGGER_DB))
        return 0
    if not args.once and not take_lock():
        print(f"A data logger is already running (port {LOCK_PORT} taken).", file=sys.stderr)
        return 2
    stock = StockHistoricalDataClient(config.ALPACA_API_KEY, config.ALPACA_API_SECRET)
    opt = OptionHistoricalDataClient(config.ALPACA_API_KEY, config.ALPACA_API_SECRET)
    trading = TradingClient(config.ALPACA_API_KEY, config.ALPACA_API_SECRET, paper=True)
    if args.once:
        n = tick(dt.datetime.now(ET), stock, opt, trading, db)
        print("nothing to record (outside the recorded hours or slot already stored)" if n is None else f"{n} contracts stored")
        return 0

    logger.info("data logger: %s every %d min, expiries <= %d days, strikes +-%.0f%% -> %s",
                config.UNDERLYING, config.LOGGER_INTERVAL_MIN, config.LOGGER_MAX_DTE,
                config.LOGGER_STRIKE_PCT * 100, config.LOGGER_DB)
    alarm = Alarm(notify)
    while True:
        try:
            n = tick(dt.datetime.now(ET), stock, opt, trading, db)
            if n is not None:
                logger.info("stored %d contracts", n)
                alarm.succeeded()
        except Exception as exc:
            logger.exception("snapshot failed")
            alarm.failed(exc)
        time.sleep(60 - dt.datetime.now(ET).second)          # check once a minute


if __name__ == "__main__":
    sys.exit(main())
