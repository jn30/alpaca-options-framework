#!/usr/bin/env python3
"""
Comb strike check on the recorded data (data/market.db, see data_logger.py).

spread_bot.py picks Comb's short put at a flat implied vol (SPREAD_COMB_IV).
For each Monday this compares that strike with the listed put whose recorded
delta (Alpaca's, from the market's IV) is nearest SPREAD_COMB_DELTA, using the
first snapshot inside the entry window. Read-only; changes nothing in trading.

    python delta_report.py          # Mondays (Comb's entry day)
    python delta_report.py --all    # every recorded day

Credit = mid of the short put minus mid of the put SPREAD_COMB_WIDTH below.
Quotes are as recorded (indicative feed without a data subscription), and a mid
is not a fill.
"""
from __future__ import annotations

import argparse
import datetime as dt
import os
import sqlite3
import sys
from pathlib import Path
from typing import Optional

import config
import spread_rules as rules

ET = config.ET


def _entry_slots(db: sqlite3.Connection, all_days: bool) -> list[tuple[dt.datetime, str, float]]:
    """(time in ET, slot, SPY) of the first snapshot of each day inside the entry window."""
    start, end = (dt.time.fromisoformat(t) for t in (config.SPREAD_ENTRY_TIME, config.SPREAD_ENTRY_END))
    out: dict[dt.date, tuple] = {}
    for slot, price in db.execute("SELECT slot, price FROM underlying_snapshots WHERE symbol = ? ORDER BY slot",
                                  (config.UNDERLYING,)):
        t = dt.datetime.fromisoformat(slot.replace("Z", "+00:00")).astimezone(ET)
        if start <= t.time() < end and (all_days or t.weekday() == 0):
            out.setdefault(t.date(), (t, slot, price))
    return list(out.values())


def _leg(puts: dict, strike: float) -> dict:
    """Strike, delta, IV and mid credit of the spread whose short put is `strike`."""
    short, long = puts[strike], puts.get(strike - config.SPREAD_COMB_WIDTH)

    def mid(q) -> Optional[float]:
        return None if q is None or q["bid"] is None or not q["ask"] else (q["bid"] + q["ask"]) / 2.0

    s, l = mid(short), mid(long)
    return {"strike": strike, "delta": short["delta"], "iv": short["iv"],
            "credit": None if s is None or l is None else round(s - l, 4)}


def compare(db: sqlite3.Connection, all_days: bool = False) -> list[dict]:
    """One row per day that has a snapshot in the entry window with deltas."""
    out = []
    for t, slot, spot in _entry_slots(db, all_days):
        quotes: dict[str, dict] = {}
        for expiry, strike, bid, ask, delta, iv in db.execute(
                'SELECT expiry, strike, bid, ask, delta, iv FROM option_chain '
                'WHERE slot = ? AND underlying = ? AND "right" = \'P\'', (slot, config.UNDERLYING)):
            quotes.setdefault(expiry, {})[strike] = {"bid": bid, "ask": ask, "delta": delta, "iv": iv}
        listed = {dt.date.fromisoformat(e) for e in quotes} | {t.date()}     # expiries are sessions
        expiry = rules.comb_expiry_nearest(t.date(), listed)
        if expiry is None or expiry.isoformat() not in quotes:
            continue
        puts = quotes[expiry.isoformat()]
        years = (dt.datetime.combine(expiry, dt.time(16, 0), tzinfo=ET) - t).total_seconds() / (365.0 * 86400.0)
        bot = rules.comb_short_strike(sorted(puts), spot, years, config.SPREAD_COMB_DELTA, config.SPREAD_COMB_IV)
        market = rules.pick_delta_strike(
            {k: q["delta"] for k, q in puts.items() if k < spot and q["delta"] is not None},
            -config.SPREAD_COMB_DELTA)
        if bot is None or market is None:
            continue
        out.append({"date": t.date(), "time": t.strftime("%H:%M"), "spot": spot, "expiry": expiry.isoformat(),
                    "bot": _leg(puts, bot), "market": _leg(puts, market)})
    return out


def render(rows: list[dict]) -> str:
    if not rows:
        return "Noch keine passenden Aufnahmen (Montag im Einstiegsfenster, mit Deltas)."

    def num(x: Optional[float], digits: int = 2) -> str:
        return "-" if x is None else f"{x:.{digits}f}"

    def side(leg: dict) -> str:
        delta = None if leg["delta"] is None else abs(leg["delta"])
        iv = None if leg["iv"] is None else leg["iv"] * 100.0
        return f"{leg['strike']:>6g} {num(delta):>5} {num(iv, 1):>5} {num(leg['credit']):>6}"

    head = f"{'Datum':<10} {'ET':<5} {'SPY':>7} {'Verfall':<10} | "
    cols = f"{'Strike':>6} {'Delta':>5} {'IV%':>5} {'Credit':>6}"
    lines = [f"{'':<{len(head) - 2}}| {'Bot (IV ' + format(config.SPREAD_COMB_IV, '.0%') + ')':<25} | "
             f"Markt (Delta {config.SPREAD_COMB_DELTA:.2f}) | Abstand",
             f"{head}{cols} | {cols} | {'$':>7}"]
    for r in rows:
        lines.append(f"{r['date'].isoformat()} {r['time']} {r['spot']:>7.2f} {r['expiry']} | {side(r['bot'])} | "
                     f"{side(r['market'])} | {r['bot']['strike'] - r['market']['strike']:>+7g}")
    known = [abs(r["bot"]["delta"]) for r in rows if r["bot"]["delta"] is not None]
    if known:
        lines.append(f"\n{len(rows)} Tag(e). Delta am Bot-Strike im Mittel {sum(known) / len(known):.2f} "
                     f"(Ziel {config.SPREAD_COMB_DELTA:.2f}), Spanne {min(known):.2f} bis {max(known):.2f}.")
    return "\n".join(lines)


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--all", action="store_true", help="every recorded day, not only Mondays")
    args = ap.parse_args()
    if not os.path.exists(config.LOGGER_DB):
        print(f"{config.LOGGER_DB} fehlt: erst den Logger laufen lassen (data_logger.py).")
        return 1
    db = sqlite3.connect(Path(config.LOGGER_DB).as_uri() + "?mode=ro", uri=True, timeout=30)
    print(render(compare(db, args.all)))
    return 0


if __name__ == "__main__":
    sys.exit(main())
