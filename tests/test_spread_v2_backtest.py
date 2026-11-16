"""Pure parts of backtest/spread_v2.py (rules of 2026-11-16) on synthetic minute data."""
import datetime as dt

from backtest import spread_v2 as v
from backtest.spread_strategies import Vertical

D = dt.date
MON, TUE, FRI = D(2026, 3, 2), D(2026, 3, 3), D(2026, 3, 6)
PUT = Vertical(short_sym="SP", long_sym="LP", short_k=670.0, width=10.0, call=False)


def flat(price, start=570, end=960):
    return [(m, price) for m in range(start, end)]


def spots(days, price=680.0):
    return {d.isoformat(): {m: price for m in range(570, 960)} for d in days}


def test_limit_pricing_opens_at_90_and_closes_at_115_percent_of_mid():
    assert v.entry_credit(1.20, legs=2, mode="limit") == 1.08
    assert v.exit_cost(0.50, intrinsic=0.0, width=10.0, legs=2, mode="limit") == 0.57
    assert v.exit_cost(0.50, intrinsic=3.0, width=10.0, legs=2, mode="limit") == 3.0   # never under intrinsic
    assert v.exit_cost(9.50, intrinsic=0.0, width=10.0, legs=2, mode="limit") == 10.0  # never over the width


def test_slip_pricing_is_mid_plus_minus_3_cents_per_leg():
    assert v.entry_credit(1.20, legs=2, mode="slip") == 1.14
    assert v.exit_cost(0.50, intrinsic=0.0, width=10.0, legs=2, mode="slip") == 0.56


def test_take_triggers_on_the_mid_and_pays_the_close_limit():
    days = [MON, TUE, FRI]
    minutes = {"SP": {MON.isoformat(): flat(1.50), TUE.isoformat(): flat(1.50, 570, 700) + flat(0.80, 700)},
               "LP": {d.isoformat(): flat(0.30) for d in days}}
    r = v.simulate(([PUT], set()), minutes, spots(days), days, MON, 600, FRI, 0.50, "limit")
    # entry 600: mark 1.20 -> credit 1.08 ; take when mark <= 0.54: Tuesday 11:40 mark 0.50 -> pay 0.57
    assert (r["entry_min"], r["credit"]) == (600, 1.08)
    assert (r["exit"], r["exit_min"], r["reason"], r["cost"]) == (TUE.isoformat(), 700, "tp", 0.57)


def test_held_to_expiry_day_and_closed_30_minutes_before_the_bell():
    days = [MON, TUE, FRI]
    minutes = {"SP": {d.isoformat(): flat(1.50) for d in days}, "LP": {d.isoformat(): flat(0.30) for d in days}}
    r = v.simulate(([PUT], set()), minutes, spots(days), days, MON, 600, FRI, 0.50, "limit")
    assert (r["exit"], r["exit_min"], r["reason"], r["cost"]) == (FRI.isoformat(), 930, "expiry_close", 1.38)


def test_entry_waits_for_the_first_synchronous_print_from_the_given_minute():
    days = [MON, FRI]
    minutes = {"SP": {d.isoformat(): flat(1.50) for d in days},
               "LP": {MON.isoformat(): flat(0.30, 640), FRI.isoformat(): flat(0.30)}}
    r = v.simulate(([PUT], set()), minutes, spots(days), days, MON, 600, FRI, 0.50, "limit")
    assert r["entry_min"] == 640
    assert v.simulate(([PUT], set()), {"SP": {}, "LP": {}}, spots(days), days, MON, 600, FRI, 0.5, "limit") is None


def test_reentry_rule():
    # flat again before 15:00 on an allowed entry day -> next minute; never after a $100 day loss
    assert v.next_entry({"exit": MON.isoformat(), "exit_min": 700}, [MON, TUE], day_loss=0.0) == (MON, 701)
    assert v.next_entry({"exit": TUE.isoformat(), "exit_min": 899}, [MON, TUE], day_loss=0.0) is None
    assert v.next_entry({"exit": TUE.isoformat(), "exit_min": 650}, [MON, TUE], day_loss=0.0) == (TUE, 651)
    assert v.next_entry({"exit": MON.isoformat(), "exit_min": 700}, [MON, TUE], day_loss=-120.0) == (TUE, 600)
    assert v.next_entry({"exit": TUE.isoformat(), "exit_min": 700}, [MON], day_loss=0.0) is None
