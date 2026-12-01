"""Pure parts of backtest/comb_variants.py on synthetic data."""
import datetime as dt

from backtest import comb_variants as cv
from backtest import credit_spread as cs
from backtest import spread_v2 as v
from backtest.spread_strategies import Vertical

D = dt.date
MON, TUE, FRI = D(2026, 3, 2), D(2026, 3, 3), D(2026, 3, 6)
PUT = Vertical(short_sym="SP", long_sym="LP", short_k=670.0, width=10.0, call=False)


def flat(price, start=570, end=960):
    return [(m, price) for m in range(start, end)]


def test_touch_stop_closes_when_spy_reaches_the_short_strike():
    days = [MON, TUE, FRI]
    spot = {d.isoformat(): {m: 680.0 for m in range(570, 960)} for d in days}
    spot[TUE.isoformat()].update({m: 669.5 for m in range(700, 960)})
    minutes = {"SP": {d.isoformat(): flat(1.50) for d in days}, "LP": {d.isoformat(): flat(0.30) for d in days}}
    r = v.simulate(([PUT], set()), minutes, spot, days, MON, 600, FRI, 0.50, "limit", stop_touch=True)
    assert (r["exit"], r["exit_min"], r["reason"], r["cost"]) == (TUE.isoformat(), 700, "stop", 1.38)
    held = v.simulate(([PUT], set()), minutes, spot, days, MON, 600, FRI, 0.50, "limit")
    assert held["reason"] == "expiry_close"                 # default: no stop


def test_iv_strike_uses_only_prints_up_to_the_entry_minute():
    t = 4.25 / 365
    chain = {float(k): [(595, cs.bs_price(700.0, k, t, 0.30, False))] for k in range(660, 700)}
    for bars in chain.values():
        bars.append((601, 0.01))                            # later prints must be ignored
    got = cv.iv_short_strike(chain, 700.0, t, 600)
    want = min(chain, key=lambda k: abs(abs(cs.bs_delta(700.0, k, t, 0.30, False)) - 0.15))
    assert got == want
    assert cv.iv_short_strike(chain, 700.0, t, 590) is None  # nothing printed yet


def test_iv_strike_ignores_stale_prints():
    chain = {680.0: [(570, 1.0)]}
    assert cv.iv_short_strike(chain, 700.0, 4.25 / 365, 640) is None


def test_trend_filter_compares_the_previous_close_with_its_average():
    closes = {D(2026, 1, 1) + dt.timedelta(days=i): 100.0 + i for i in range(60)}
    day = D(2026, 1, 1) + dt.timedelta(days=60)
    assert cv.uptrend(closes, day, 50) is True
    closes[day - dt.timedelta(days=1)] = 50.0
    assert cv.uptrend(closes, day, 50) is False
    closes[day] = 500.0                                     # today's close is not known yet
    assert cv.uptrend(closes, day, 50) is False
    assert cv.uptrend(closes, D(2026, 1, 20), 50) is None   # not enough history


def trade(entry, exit_, credit, cost):
    return {"entry": entry, "entry_min": 600, "exit": exit_, "exit_min": 700, "credit": credit, "cost": cost,
            "width": 10.0}


def test_account_sizes_from_cash_and_tracks_the_worst_drawdown():
    ts = [trade("2026-01-05", "2026-01-06", 1.0, 0.5), trade("2026-01-12", "2026-01-13", 1.0, 10.0)]
    r = cv.account(ts, 10000.0, 1.0)
    # 11 contracts (900 $ risk each): +550 ; then 11 contracts: -9,900
    assert (r["end"], r["max_dd_pct"], r["trades"]) == (650.0, -93.8, 2)
    small = cv.account(ts, 10000.0, 0.2)                    # 2 contracts: +100, -1,800
    assert (small["end"], small["max_dd_pct"]) == (8300.0, -17.8)


def test_go_needs_edge_in_every_year_and_a_survivable_account():
    row = {"variant": "x_limit", "mean": 5.0, "t_monthly": 2.1, "y2024": 1, "y2025": 1, "y2026": 1}
    good = {"end": 12000.0, "start": 10000.0, "max_dd_pct": -30.0}
    assert cv.go(row, good) is True
    assert cv.go({**row, "t_monthly": 1.9}, good) is False
    assert cv.go({**row, "y2025": -1}, good) is False
    assert cv.go(row, {**good, "max_dd_pct": -50.0}) is False
    assert cv.go(row, {**good, "end": 9000.0}) is False
