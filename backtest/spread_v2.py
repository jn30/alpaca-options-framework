#!/usr/bin/env python3
"""
Backtest of the spread bot's rules of 2026-11-16 (Nectar + Comb, user spec
"Step 5") on Alpaca option minute bars, 2024-02 to 2026-10.

PRE-REGISTERED (written before the first run, do not tune afterwards)
-------------------------------------------------------------------
Primary variants: "nectar_limit" and "comb_limit" — prices exactly at the
rule limits, the worst fills the rules allow: open at 90% of the mid credit,
close at 115% of the mid debit (never under intrinsic, never over the wing).
GO for a book only if BOTH hold for its primary variant, per contract:
  1. mean P&L per trade > 0 with t >= 2 (t on monthly sums)
  2. positive total in each calendar year 2024, 2025 and 2026
Context only: "*_slip" = mid -/+ 0.03 $ per leg (the 2026-11-14 model), and
the account simulations.

Rules simulated (spread_rules.py)
---------------------------------
Nectar: Monday or Tuesday, 10:00-15:00 ET, whenever the book is flat (re-entry
  the minute after a close). Strikes from SPY at that minute; expiry 3 days out
  or the next session with prints through Friday. Take: mid <= 75% of credit.
Comb: Monday 10:00-15:00 ET, whenever flat. Expiry = Friday nearest 7 days
  (3-11). Short put = strike with a trade that day nearest 15 delta at 18% IV
  (Black-Scholes, r 4%, q 1.3%), long put 10 below. Take: mid <= 50% of credit.
Both: held otherwise and closed 30 min before the bell on expiry day. The
  100 $ day stop blocks a same-day re-entry after realized losses of 100 $,
  assuming the usual size (Nectar 2, Comb 10 contracts).

Model limits (as backtest/spread_strategies.py): trade prints, not NBBO; a
spread is marked only where its legs printed within 5 minutes; Nectar's far
call legs use their last print. Early assignment is not modelled. The account
simulation sizes each trade from equity at its entry (Nectar inside 1,000 $ and
the cash, max 10; Comb 10 if it fits the cash and 40% of 25,000 $); a trade it
cannot afford is skipped, later re-entries are not re-derived.

    python backtest/spread_v2.py
"""
from __future__ import annotations

import argparse
import csv
import datetime as dt
import sys
from collections import defaultdict
from pathlib import Path
from typing import Optional

_REPO_ROOT = Path(__file__).resolve().parent.parent
if str(_REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(_REPO_ROOT))

import spread_rules as rules
from backtest.spread_strategies import (
    Vertical, _last_print, _prices, _spot, mark, summarize, verdict,
)

DEFAULT_START = dt.date(2024, 2, 1)
DEFAULT_END = dt.date(2026, 10, 30)
RESULTS = Path(__file__).resolve().parent / "results" / "spread_v2"
ENTRY_MIN, ENTRY_END, CLOSE_MIN = 600, 900, 930
TP = {"nectar": 0.75, "comb": 0.50}
ENTRY_WEEKDAYS = {"nectar": (0, 1), "comb": (0,)}
USUAL_QTY = {"nectar": 2, "comb": 10}
DAY_STOP = 100.0
SLIP = 0.03
MODES = ("limit", "slip")
START_CASH = (1140.0, 30000.0)


# ── Pricing ───────────────────────────────────────────────────────────────────

def entry_credit(mid: float, legs: int, mode: str) -> float:
    if mode == "limit":
        return rules.open_limit(mid)
    return round(mid - SLIP * legs, 2)


def exit_cost(mid: float, intrinsic: float, width: float, legs: int, mode: str) -> float:
    if mode == "limit":
        px = rules.close_limit(mid, width)
    else:
        px = round(mid + SLIP * legs, 2)
    return round(min(max(px, intrinsic), width), 2)


# ── One position ──────────────────────────────────────────────────────────────

def simulate(position, minutes: dict, spot: dict, days: list[dt.date], day: dt.date, from_min: int,
             expiry: dt.date, tp_frac: float, mode: str, stop_touch: bool = False) -> Optional[dict]:
    """Open at the first synchronous print at or after `from_min` (before 15:00)
    on `day`, then manage to the take or the expiry-day close. $ per share.
    stop_touch: also close once SPY reaches a short strike (comb_variants.py)."""
    verticals, far = position
    legs = 2 * len(verticals)
    width = max(v.width for v in verticals)
    carry: dict[str, float] = {}

    def value(iso: str, m: int) -> Optional[float]:
        s = _spot(spot, iso, m)
        px = _prices(verticals, far, minutes, iso, m, carry)
        if s is None or px is None:
            return None
        return sum(mark(v, px, s) for v in verticals)

    def intrinsic(iso: str, m: int) -> float:
        s = _spot(spot, iso, m) or 0.0
        return sum(mark(v, {v.short_sym: 0.0, v.long_sym: 0.0}, s) for v in verticals)

    e = day.isoformat()
    credit = entry_min = None
    for m in range(max(from_min, ENTRY_MIN), ENTRY_END):
        val = value(e, m)
        if val is not None:
            credit, entry_min = entry_credit(val, legs, mode), m
            break
    if credit is None or credit <= 0.05:
        return None
    base = {"entry": e, "entry_min": entry_min, "credit": credit}

    for d in days:
        if d < day or d > expiry:
            continue
        iso = d.isoformat()
        last_min = max(spot.get(iso, {}), default=959)
        close_min = min(CLOSE_MIN, last_min - 29) if d == expiry else None
        last_val = None
        for m in range(entry_min + 1 if d == day else 570, 960 if close_min is None else close_min + 15):
            if close_min is not None and m >= close_min:
                val = value(iso, m)
                if val is None and m < close_min + 14:
                    continue
                if val is None:
                    val = last_val if last_val is not None else 0.0
                cost = exit_cost(val, intrinsic(iso, m), width, legs, mode)
                return {**base, "cost": cost, "exit": iso, "exit_min": close_min, "reason": "expiry_close"}
            val = value(iso, m)
            if val is None:
                continue
            last_val = val
            if rules.take_reached(val, credit, tp_frac):
                cost = exit_cost(val, intrinsic(iso, m), width, legs, mode)
                return {**base, "cost": cost, "exit": iso, "exit_min": m, "reason": "tp"}
            if stop_touch:
                s = _spot(spot, iso, m)
                if any((s >= v.short_k) if v.call else (s <= v.short_k) for v in verticals):
                    return {**base, "cost": exit_cost(val, intrinsic(iso, m), width, legs, mode),
                            "exit": iso, "exit_min": m, "reason": "stop"}
        for v in verticals:
            for sym in (v.short_sym, v.long_sym):
                if sym in far:
                    p = _last_print(minutes.get(sym, {}).get(iso, []), 959, None)
                    if p is not None:
                        carry[sym] = p
    return None


def next_entry(trade: dict, entry_days: list[dt.date], day_loss: float):
    """Where the book may open next after `trade` closed: the next minute of
    the same day if that is an entry day, before 15:00, and the day stop was
    not hit; else 10:00 of the next entry day; else None."""
    exit_day = dt.date.fromisoformat(trade["exit"])
    nxt = trade["exit_min"] + 1
    if exit_day in entry_days and day_loss > -DAY_STOP and nxt < ENTRY_END:
        return exit_day, max(nxt, ENTRY_MIN)
    later = [d for d in entry_days if d > exit_day]
    return (later[0], ENTRY_MIN) if later else None


# ── Data (Alpaca) ─────────────────────────────────────────────────────────────

def _listed_puts(opt, day: dt.date, expiry: dt.date, s0: float, use_cache: bool) -> list[float]:
    """Put strikes of `expiry` (88-100% of spot) that traded on `day`."""
    import math
    from backtest import credit_spread as cs
    from backtest import engine as bt
    from strikes import build_occ_symbol
    ks = list(range(math.floor(s0 * 0.88), math.floor(s0) + 1))
    syms = {build_occ_symbol("SPY", expiry, "PUT", k): k for k in ks}
    raw = bt._cached(f"v2_listed_{day}_{expiry}_{ks[0]}_{ks[-1]}",
                     lambda: cs.fetch_daily_option_bars(opt, list(syms), day, day), use_cache)
    return sorted(float(k) for s, k in syms.items() if raw.get(s, {}).get(day.isoformat()))


def _position(book: str, opt, day: dt.date, m: int, s0: float, day_set: set, end: dt.date, use_cache: bool):
    """[(expiry, (verticals, far), symbols, width)] candidates for opening at (day, m)."""
    from strikes import build_occ_symbol
    out = []
    if book == "nectar":
        k = rules.nectar_strikes(s0)
        for exp in rules.nectar_expiries(day, day_set):
            if exp > end:
                continue
            sym = {n: build_occ_symbol("SPY", exp, "CALL" if "call" in n else "PUT", k[n]) for n in k}
            verts = [Vertical(sym["short_put"], sym["long_put"], k["short_put"], 5.0, False),
                     Vertical(sym["short_call"], sym["long_call"], k["short_call"], 3.0, True)]
            out.append((exp, (verts, {sym["short_call"], sym["long_call"]}), list(sym.values()), 5.0))
        return out
    exp = rules.comb_expiry_nearest(day, day_set)
    if exp is None or exp > end:
        return out
    listed = _listed_puts(opt, day, exp, s0, use_cache)
    t = ((exp - day).days * 1440 + 960 - m) / 1440.0 / 365.0
    short = rules.comb_short_strike(listed, s0, t, 0.15, 0.18)
    if short is None or short - 10 not in listed:
        return out
    sp, lp = (build_occ_symbol("SPY", exp, "PUT", short), build_occ_symbol("SPY", exp, "PUT", short - 10))
    out.append((exp, ([Vertical(sp, lp, short, 10.0, False)], set()), [sp, lp], 10.0))
    return out


def run(start: dt.date, end: dt.date, use_cache: bool = True) -> list[dict]:
    from backtest.spread_strategies import _legs_minutes, _load
    opt, spot = _load(start, end, use_cache)
    days = sorted(dt.date.fromisoformat(d) for d in spot)
    day_set = set(days)
    weeks: dict[tuple, list[dt.date]] = defaultdict(list)
    for d in days:
        if d >= start:
            weeks[d.isocalendar()[:2]].append(d)
    trades: list[dict] = []
    for wk in sorted(weeks):
        for book in ("nectar", "comb"):
            entry_days = [d for d in weeks[wk] if d.weekday() in ENTRY_WEEKDAYS[book]]
            for mode in MODES:
                cursor = (entry_days[0], ENTRY_MIN) if entry_days else None
                realized: dict[str, float] = defaultdict(float)
                while cursor:
                    day, m = cursor
                    s0 = _spot(spot, day.isoformat(), m)
                    result = None
                    if s0 is not None:
                        for exp, pos, syms, width in _position(book, opt, day, m, s0, day_set, end, use_cache):
                            minutes = _legs_minutes(opt, book, syms, day, exp, use_cache)
                            result = simulate(pos, minutes, spot, days, day, m, exp, TP[book], mode)
                            if result:
                                result.update(expiry=exp.isoformat(), width=width, spot=round(s0, 2),
                                              short_put=pos[0][0].short_k)
                                break
                    if result is None:
                        later = [d for d in entry_days if d > day]
                        cursor = (later[0], ENTRY_MIN) if later else None
                        continue
                    pnl = round((result["credit"] - result["cost"]) * 100.0, 2)
                    trades.append({"variant": f"{book}_{mode}", "strategy": book, "mode": mode, "pnl": pnl,
                                   **result})
                    realized[result["exit"]] += pnl * USUAL_QTY[book]
                    cursor = next_entry(result, entry_days, realized[result["exit"]])
        print(f"week {wk[0]}-{wk[1]:02d} done ({len(trades)} trade rows)", flush=True)
    return trades


# ── Account ───────────────────────────────────────────────────────────────────

def account_sim(trades: list[dict], start_cash: float) -> dict:
    """Both books on one account, sized from equity at each entry."""
    equity, low, n, skipped = start_cash, start_cash, 0, 0
    open_pos: list[dict] = []
    for t in sorted(trades, key=lambda t: (t["entry"], t["entry_min"])):
        now = (t["entry"], t["entry_min"])
        for p in [p for p in open_pos if (p["exit"], p["exit_min"]) <= now]:
            equity += p["pnl"]
            open_pos.remove(p)
        low = min(low, equity)
        if any(p["strategy"] == t["strategy"] for p in open_pos):
            continue
        free = equity - sum(p["risk"] for p in open_pos)
        if t["strategy"] == "nectar":
            q = rules.nectar_qty(t["credit"], free)
        else:
            q = rules.comb_qty(t["credit"], free, 25000.0)
        if q <= 0:
            skipped += 1
            continue
        open_pos.append({**t, "risk": (t["width"] - t["credit"]) * 100.0 * q,
                         "pnl": (t["credit"] - t["cost"]) * 100.0 * q})
        n += 1
    for p in open_pos:
        equity += p["pnl"]
    low = min(low, equity)
    return {"start": start_cash, "end": round(equity, 2), "low": round(low, 2), "trades": n, "skipped": skipped}


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--start", type=dt.date.fromisoformat, default=DEFAULT_START)
    ap.add_argument("--end", type=dt.date.fromisoformat, default=DEFAULT_END)
    ap.add_argument("--no-cache", action="store_true")
    ap.add_argument("--out", default=str(RESULTS))
    args = ap.parse_args()
    trades = run(args.start, args.end, not args.no_cache)
    if not trades:
        print("no trades")
        return 1
    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    with (out / "trades.csv").open("w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=list(trades[0]))
        w.writeheader()
        w.writerows(trades)
    rows = summarize(trades)
    with (out / "summary.csv").open("w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=list(rows[0]))
        w.writeheader()
        w.writerows(rows)
    print()
    for r in rows:
        print(r)
    print()
    for v in ("nectar_limit", "comb_limit"):
        print(verdict(rows, v))
    print("\nAccount simulation (both books, sized from equity):")
    for mode in MODES:
        for cash in START_CASH:
            print(f"  {mode}: {account_sim([t for t in trades if t['mode'] == mode], cash)}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
