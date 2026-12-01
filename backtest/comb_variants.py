#!/usr/bin/env python3
"""
Can Comb's large losses be avoided? Backtest of three changes to Comb on Alpaca
option minute bars, 2024-02 to 2026-10 (same data and pricing as spread_v2.py).

PRE-REGISTERED (2026-11-27, written before the first run, do not tune afterwards)
-------------------------------------------------------------------------------
Variants, each changing exactly one thing; no combinations, no other settings:
  base   the bot's rules (short put = 15 delta at a flat 18% IV)
  iv     short put = 15 delta at each strike's own implied vol, from prints of
         the last 30 minutes up to the entry minute
  touch  base, plus close as soon as SPY is at or below the short strike
  trend  base, but no entry while SPY's previous close is below the mean of its
         previous 50 closes
A variant is GO only if, with prices at the rule limits ("limit"), ALL hold:
  1. mean P&L per contract and trade > 0 with t >= 2 (t on monthly sums)
  2. positive total in each of 2024, 2025 and 2026
  3. account from 10,000 $ using ALL cash per trade (as the bot sizes now):
     ends above the start and never draws down 50% or more
Context only: "slip" prices (mid -/+ 0.03 $ per leg) and 20% sizing.
Three variants on one data set: a single narrow pass would still be weak
evidence. Prior knowledge: the 2026-11-14 version (7+ days to expiry) already
chose its strike by market IV and was NO-GO, as was its touch stop.

Model limits as spread_v2.py: trade prints, not NBBO; no early assignment;
account trades are sized from realized cash at entry.

    python backtest/comb_variants.py
"""
from __future__ import annotations

import argparse
import csv
import datetime as dt
import math
import sys
from collections import defaultdict
from pathlib import Path
from typing import Optional

_REPO_ROOT = Path(__file__).resolve().parent.parent
if str(_REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(_REPO_ROOT))

import spread_rules as rules
from backtest import credit_spread as cs
from backtest import spread_v2 as v2
from backtest.spread_strategies import Vertical, _last_print, _legs_minutes, _load, _minute_bars, _spot, summarize

RESULTS = Path(__file__).resolve().parent / "results" / "comb_variants"
VARIANTS = ("base", "iv", "touch", "trend")
DELTA, WIDTH = 0.15, 10.0
IV_STALE = 30          # minutes
TREND_DAYS = 50
START_CASH = 10000.0
SHARES = (1.0, 0.2)
MAX_DD_PCT = -50.0


# ── Pure parts ────────────────────────────────────────────────────────────────

def iv_short_strike(chain: dict[float, list], spot: float, t: float, minute: int) -> Optional[float]:
    """Put strike nearest 15 delta at its own implied vol, from {strike:
    [(minute, price)]} using each strike's last print in (minute-30, minute]."""
    px = {}
    for k, bars in chain.items():
        p = _last_print(bars, minute, IV_STALE)
        if p is not None:
            px[k] = p
    return cs.choose_short(px, spot, t, False, DELTA)


def uptrend(closes: dict[dt.date, float], day: dt.date, n: int) -> Optional[bool]:
    """Is the last close before `day` at or above the mean of the last `n`
    closes before `day`? None without n closes."""
    prior = [closes[d] for d in sorted(closes) if d < day][-n:]
    return None if len(prior) < n else prior[-1] >= sum(prior) / n


def account(trades: list[dict], start: float, share: float) -> dict:
    """One position at a time; contracts = as many as `share` of the cash covers
    at worst-case loss."""
    cash = peak = start
    dd = 0.0
    n = 0
    for t in sorted(trades, key=lambda t: (t["entry"], t["entry_min"])):
        q = rules.comb_qty(t["credit"], cash * share, 0.0, t["width"], None)
        if q <= 0:
            continue
        cash += (t["credit"] - t["cost"]) * 100.0 * q
        n += 1
        peak = max(peak, cash)
        dd = min(dd, cash / peak - 1.0)
    return {"start": start, "end": round(cash, 2), "max_dd_pct": round(dd * 100.0, 1), "trades": n}


def go(row: dict, full: dict) -> bool:
    return (row["mean"] > 0 and row["t_monthly"] >= 2
            and min(row["y2024"], row["y2025"], row["y2026"]) > 0
            and full["end"] > full["start"] and full["max_dd_pct"] > MAX_DD_PCT)


# ── Data (Alpaca) ─────────────────────────────────────────────────────────────

def _daily_closes(start: dt.date, end: dt.date, use_cache: bool) -> dict[dt.date, float]:
    import config
    from alpaca.data.enums import Adjustment
    from alpaca.data.historical import StockHistoricalDataClient
    from alpaca.data.requests import StockBarsRequest
    from alpaca.data.timeframe import TimeFrame
    from backtest import engine as bt

    def fetch():
        stock = StockHistoricalDataClient(config.ALPACA_API_KEY, config.ALPACA_API_SECRET)
        bars = stock.get_stock_bars(StockBarsRequest(
            symbol_or_symbols="SPY", timeframe=TimeFrame.Day, adjustment=Adjustment.ALL,
            start=dt.datetime.combine(start - dt.timedelta(days=120), dt.time(), tzinfo=config.ET),
            end=dt.datetime.combine(end, dt.time(23, 0), tzinfo=config.ET)))
        return {b.timestamp.astimezone(config.ET).date(): float(b.close) for b in bars.data["SPY"]}

    return bt._cached(f"cv_daily_{start}_{end}", fetch, use_cache)


def _iv_position(opt, day: dt.date, m: int, s0: float, day_set: set, end: dt.date, use_cache: bool):
    """Like spread_v2._position for Comb, with the strike chosen by market IV."""
    import config
    from backtest import engine as bt
    from strikes import build_occ_symbol
    exp = rules.comb_expiry_nearest(day, day_set)
    if exp is None or exp > end:
        return []
    ks = list(range(math.floor(s0 * 0.88), math.floor(s0) + 1))
    syms = {build_occ_symbol("SPY", exp, "PUT", k): float(k) for k in ks}
    raw = bt._cached(f"cv_chain_{day}_{exp}_{ks[0]}_{ks[-1]}", lambda: _minute_bars(     # short file name
        opt, list(syms), dt.datetime.combine(day, dt.time(9, 30), tzinfo=config.ET),
        dt.datetime.combine(day, dt.time(16, 0), tzinfo=config.ET)), use_cache)
    chain = {k: raw.get(sym, {}).get(day.isoformat(), []) for sym, k in syms.items()}
    t = ((exp - day).days * 1440 + 960 - m) / 1440.0 / 365.0
    short = iv_short_strike(chain, s0, t, m)
    if short is None or not chain.get(short - WIDTH):
        return []
    sp, lp = (build_occ_symbol("SPY", exp, "PUT", short), build_occ_symbol("SPY", exp, "PUT", short - WIDTH))
    return [(exp, ([Vertical(sp, lp, short, WIDTH, False)], set()), [sp, lp], WIDTH)]


def run(start: dt.date, end: dt.date, use_cache: bool = True) -> list[dict]:
    opt, spot = _load(start, end, use_cache)
    days = sorted(dt.date.fromisoformat(d) for d in spot)
    day_set = set(days)
    closes = _daily_closes(start, end, use_cache)
    mondays = [d for d in days if d >= start and d.weekday() == 0]
    trades: list[dict] = []
    for day in mondays:
        for variant in VARIANTS:
            if variant == "trend" and not uptrend(closes, day, TREND_DAYS):
                continue
            for mode in v2.MODES:
                m, loss = v2.ENTRY_MIN, 0.0
                while m is not None:
                    s0 = _spot(spot, day.isoformat(), m)
                    if s0 is None:
                        break
                    choose = _iv_position if variant == "iv" else \
                        (lambda *a: v2._position("comb", *a))
                    result = None
                    for exp, pos, syms, width in choose(opt, day, m, s0, day_set, end, use_cache):
                        minutes = _legs_minutes(opt, "comb", syms, day, exp, use_cache)
                        result = v2.simulate(pos, minutes, spot, days, day, m, exp, v2.TP["comb"], mode,
                                             stop_touch=variant == "touch")
                        if result:
                            result.update(expiry=exp.isoformat(), width=width, spot=round(s0, 2),
                                          short_put=pos[0][0].short_k)
                    if result is None:
                        break
                    pnl = round((result["credit"] - result["cost"]) * 100.0, 2)
                    trades.append({"variant": f"{variant}_{mode}", "strategy": "comb", "mode": mode,
                                   "pnl": pnl, **result})
                    if result["exit"] == day.isoformat():       # flat again the same Monday
                        loss += pnl * v2.USUAL_QTY["comb"]
                    nxt = v2.next_entry(result, [day], loss)
                    m = nxt[1] if nxt else None
        print(f"{day} done ({len(trades)} trade rows)", flush=True)
    return trades


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--start", type=dt.date.fromisoformat, default=v2.DEFAULT_START)
    ap.add_argument("--end", type=dt.date.fromisoformat, default=v2.DEFAULT_END)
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
    by_variant = defaultdict(list)
    for t in trades:
        by_variant[t["variant"]].append(t)
    for r in rows:
        for share in SHARES:
            a = account(by_variant[r["variant"]], START_CASH, share)
            r[f"end_{share:.0%}"], r[f"dd_{share:.0%}"] = a["end"], a["max_dd_pct"]
        full = account(by_variant[r["variant"]], START_CASH, 1.0)
        r["verdict"] = ("GO" if go(r, full) else "NO-GO") if r["variant"].endswith("_limit") else "context"
    with (out / "summary.csv").open("w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=list(rows[0]))
        w.writeheader()
        w.writerows(rows)
    report = "\n".join(str(r) for r in rows)
    (out / "report.txt").write_text(report + "\n", encoding="utf-8")
    print("\n" + report)
    return 0


if __name__ == "__main__":
    sys.exit(main())
