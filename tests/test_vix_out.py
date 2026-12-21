"""VIX defense for Comb: close when VIX is 30% over the last close before the entry
week, read from 15:45 ET only."""
import datetime as dt

import pytest

import spread_bot as b
import vix
from test_spread_bot import _state
from test_spread_tick import NECTAR, PLANS, _env, _with, at

FRI_BEFORE, MONDAY, EXPIRY = dt.date(2026, 11, 13), dt.date(2026, 11, 16), dt.date(2026, 11, 20)


def stamp(day, hh=8, mm=0):
    return int(dt.datetime(day.year, day.month, day.day, hh, mm, tzinfo=dt.timezone.utc).timestamp())


class Feed:
    """Stands in for the Yahoo chart endpoint."""

    def __init__(self, live=25.46, closes=None, age_s=900, now=None, fail=False):
        self.closes = {FRI_BEFORE - dt.timedelta(days=1): 17.0, FRI_BEFORE: 19.30, MONDAY: 24.0} \
            if closes is None else closes
        self.live, self.age_s, self.now, self.fail, self.calls = live, age_s, now, fail, 0

    def __call__(self, params):
        self.calls += 1
        if self.fail:
            raise OSError("down")
        now = self.now or at(17, 15, 50)
        return {"meta": {"regularMarketPrice": self.live,
                         "regularMarketTime": int(now.timestamp()) - self.age_s},
                "timestamp": [stamp(d) for d in self.closes],
                "indicators": {"quote": [{"close": list(self.closes.values())}]}}


def comb():
    return _state(expiry=EXPIRY.isoformat())


def feed(monkeypatch, **kw):
    f = Feed(**kw)
    monkeypatch.setattr(vix, "_chart", f)
    return f


# ── The rule ─────────────────────────────────────────────────────────────────

def test_out_when_vix_is_30_percent_over_the_friday_before_entry(monkeypatch):
    feed(monkeypatch, live=25.46)
    assert vix.vix_out(MONDAY, at(17, 15, 50)) == {"vix_out": True, "vix": 25.46, "vix_ref": 19.30,
                                                   "vix_line": 25.09}


def test_not_out_below_the_line(monkeypatch):
    feed(monkeypatch, live=24.90)
    assert vix.vix_out(MONDAY, at(17, 15, 50))["vix_out"] is False


def test_the_line_itself_counts(monkeypatch):
    feed(monkeypatch, live=26.0, closes={FRI_BEFORE: 20.0})
    assert vix.vix_out(MONDAY, at(17, 15, 50))["vix_out"] is True


def test_reference_is_the_last_close_before_the_week_also_after_a_holiday_friday(monkeypatch):
    feed(monkeypatch, live=25.0, closes={FRI_BEFORE - dt.timedelta(days=1): 18.0, FRI_BEFORE: None, MONDAY: 40.0})
    assert vix.vix_out(MONDAY, at(17, 15, 50))["vix_ref"] == 18.0


@pytest.mark.parametrize("now", [at(17, 14, 30), at(17, 15, 44), at(17, 16, 0), at(21, 15, 50)])
def test_vix_is_not_read_outside_the_window(monkeypatch, now):
    f = feed(monkeypatch, live=30.0)
    assert vix.vix_out(MONDAY, now) == {"vix_out": False}
    assert f.calls == 0


@pytest.mark.parametrize("kw", [{"fail": True}, {"live": None}, {"closes": {}},
                                {"closes": {dt.date(2026, 10, 1): 19.3}},        # reference far too old
                                {"age_s": 3600}])                                # live value stale
def test_missing_or_stale_data_does_nothing(monkeypatch, kw):
    feed(monkeypatch, **kw)
    r = vix.vix_out(MONDAY, at(17, 15, 50))
    assert r["vix_out"] is False and r.get("missing") is True


# ── In the minute loop ───────────────────────────────────────────────────────

def test_open_comb_is_closed_when_vix_is_out(monkeypatch):
    t, log = _env(monkeypatch, 5000, plans={}, marks={"comb": 1.20}, fill=1.30)
    feed(monkeypatch, live=25.46)
    st = b.tick(at(17, 15, 50), None, None, t, comb(), True)
    assert log["closed"] == [("comb", 1.38)]                    # same limit as the take-profit
    assert log["exits"] == [("comb", "vix_out", 1.30)] and st["comb"] is None


def test_open_comb_stays_below_the_line_and_keeps_the_values_for_status(monkeypatch):
    t, log = _env(monkeypatch, 5000, plans={}, marks={"comb": 1.20}, fill=1.30)
    feed(monkeypatch, live=24.90)
    st = b.tick(at(17, 15, 50), None, None, t, comb(), True)
    assert log["closed"] == []
    assert (st["comb"]["vix"], st["comb"]["vix_ref"], st["comb"]["vix_line"]) == (24.90, 19.30, 25.09)


def test_no_vix_close_at_half_past_two(monkeypatch):
    t, log = _env(monkeypatch, 5000, plans={}, marks={"comb": 1.20}, fill=1.30)
    f = feed(monkeypatch, live=30.0, now=at(17, 14, 30))
    b.tick(at(17, 14, 30), None, None, t, comb(), True)
    assert log["closed"] == [] and f.calls == 0


def test_take_profit_keeps_its_reason_when_vix_is_out_too(monkeypatch):
    t, log = _env(monkeypatch, 5000, plans={}, marks={"comb": 0.25}, fill=0.27)
    feed(monkeypatch, live=30.0)
    b.tick(at(17, 15, 50), None, None, t, comb(), True)
    assert log["exits"] == [("comb", "buyback", 0.27)]


def test_nectar_is_not_touched_by_the_vix_rule(monkeypatch):
    t, log = _env(monkeypatch, 5000, plans={}, marks={"nectar": 1.30}, fill=1.40)
    f = feed(monkeypatch, live=40.0)
    b.tick(at(17, 15, 50), None, None, t, _with(nectar=dict(NECTAR)), True)
    assert log["closed"] == [] and f.calls == 0


def test_expiry_day_close_wins_and_vix_is_not_read(monkeypatch):
    t, log = _env(monkeypatch, 5000, plans={}, marks={"comb": 1.20}, fill=1.30)
    f = feed(monkeypatch, live=40.0, now=at(20, 15, 50))
    b.tick(at(20, 15, 50), None, None, t, comb(), True)
    assert log["exits"] == [("comb", "expiry_close", 1.30)] and f.calls == 0


def test_missing_vix_closes_nothing_but_says_so_once(monkeypatch):
    t, log = _env(monkeypatch, 5000, plans={}, marks={"comb": 1.20}, fill=1.30)
    sent = []
    monkeypatch.setattr(b, "notify", sent.append)
    feed(monkeypatch, fail=True)
    st = b.tick(at(17, 15, 50), None, None, t, comb(), True)
    st = b.tick(at(17, 15, 51), None, None, t, st, True)
    assert log["closed"] == [] and len(sent) == 1 and "VIX" in sent[0]


def test_unfilled_vix_close_is_retried_every_minute_and_reported_once(monkeypatch):
    t, log = _env(monkeypatch, 5000, plans={}, marks={"comb": 1.20}, fill=None)
    sent = []
    monkeypatch.setattr(b, "notify", sent.append)
    feed(monkeypatch, live=30.0)
    st = b.tick(at(17, 15, 50), None, None, t, comb(), True)
    st = b.tick(at(17, 15, 51), None, None, t, st, True)
    assert log["closed"] == [("comb", 1.38), ("comb", 1.38)] and len(sent) == 1 and st["comb"] is not None


def test_dry_run_sends_no_order(monkeypatch):
    t, log = _env(monkeypatch, 5000, plans={}, marks={"comb": 1.20}, fill=1.30)
    feed(monkeypatch, live=30.0)
    b.tick(at(17, 15, 50), None, None, t, comb(), False)
    assert log["closed"] == []


def test_monday_entry_ignores_vix_completely(monkeypatch):
    t, log = _env(monkeypatch, 30000, plans={"comb": PLANS["comb"]})
    f = feed(monkeypatch, live=80.0)
    b.tick(at(16, 10, 5), None, None, t, b.empty_state(), True)
    assert log["entered"] == [("comb", 10)] and f.calls == 0


# ── Reference week = the week of the entry ───────────────────────────────────

def test_a_midweek_entry_uses_its_own_monday_not_the_expiry_week(monkeypatch):
    feed(monkeypatch, live=25.46, now=at(24, 15, 50),
         closes={FRI_BEFORE: 19.30, dt.date(2026, 11, 20): 30.0})
    tuesday = dt.date(2026, 11, 17)                         # expires Friday of the following week
    assert vix.vix_out(tuesday, at(17, 15, 50).replace(day=24))["vix_ref"] == 19.30


def test_the_loop_passes_the_entry_date_to_the_exit_rule(monkeypatch):
    t, log = _env(monkeypatch, 5000, plans={}, marks={"comb": 1.20}, fill=1.30)
    feed(monkeypatch, live=25.46, now=at(18, 15, 50))
    st = _state(entry_date="2026-11-17", expiry="2026-11-27")
    b.tick(at(18, 15, 50), None, None, t, st, True)
    assert log["exits"] == [("comb", "vix_out", 1.30)]


# ── Re-entry Tuesday to Friday ───────────────────────────────────────────────

def closed_before(**extra):
    return {**b.empty_state(), "entered": {"comb": "2026-11-16"}, **extra}


def reentry(monkeypatch, when, state=None, **kw):
    t, log = _env(monkeypatch, 30000, plans={"comb": PLANS["comb"]})
    sent = []
    monkeypatch.setattr(b, "notify", lambda text: "COMB" in text and sent.append(text))
    f = feed(monkeypatch, now=when, **kw)
    st = b.tick(when, None, None, t, closed_before() if state is None else state, True)
    return log, f, sent, st, t


@pytest.mark.parametrize("day", [17, 18, 19, 20])
def test_reenters_tuesday_to_friday_after_a_close_while_vix_is_under_the_line(monkeypatch, day):
    log, *_ = reentry(monkeypatch, at(day, 10, 5), live=25.08)
    assert log["entered"] == [("comb", 10)]


@pytest.mark.parametrize("live", [25.09, 40.0])
def test_no_reentry_at_or_over_the_line_and_one_message(monkeypatch, live):
    log, f, sent, st, t = reentry(monkeypatch, at(17, 10, 5), live=live)
    b.tick(at(17, 10, 6), None, None, t, st, True)
    assert log["entered"] == [] and len(sent) == 1 and "VIX" in sent[0]


def test_no_reentry_when_vix_cannot_be_read(monkeypatch):
    log, f, sent, *_ = reentry(monkeypatch, at(17, 10, 5), fail=True)
    assert log["entered"] == [] and len(sent) == 1


def test_no_midweek_entry_before_the_first_comb_trade(monkeypatch):
    log, f, *_ = reentry(monkeypatch, at(17, 10, 5), state=b.empty_state(), live=15.0)
    assert log["entered"] == [] and f.calls == 0


@pytest.mark.parametrize("hh,mm", [(9, 45), (15, 0), (15, 50)])
def test_reentry_keeps_the_entry_window(monkeypatch, hh, mm):
    log, *_ = reentry(monkeypatch, at(17, hh, mm), live=15.0)
    assert log["entered"] == []


def test_reentry_waits_for_the_open_spread_to_close(monkeypatch):
    t, log = _env(monkeypatch, 30000, plans={"comb": PLANS["comb"]}, marks={"comb": 0.40})
    feed(monkeypatch, live=15.0, now=at(17, 10, 5))
    b.tick(at(17, 10, 5), None, None, t, comb(), True)
    assert log["entered"] == []


def test_reentry_respects_the_day_stop(monkeypatch):
    st = closed_before()
    st["day"] = {"date": "2026-11-17", "realized": {}, "base": {}, "blocked": ["comb"]}
    log, *_ = reentry(monkeypatch, at(17, 10, 5), state=st, live=15.0)
    assert log["entered"] == []


def test_reentry_can_be_switched_off(monkeypatch):
    monkeypatch.setattr(b.config, "SPREAD_COMB_REENTRY", False)
    log, *_ = reentry(monkeypatch, at(17, 10, 5), live=15.0)
    assert log["entered"] == []


# ── Re-entry only while SPY is not below its 50-day average (2026-12-11) ─────

def downtrend(stock, day):
    return [700.0] * 49 + [600.0]


@pytest.mark.parametrize("closes,entered", [
    ([600.0] * 49 + [700.0], [("comb", 10)]),   # above the average
    ([700.0] * 50, [("comb", 10)]),             # on it
    ([700.0] * 49 + [600.0], []),               # below it
    ([700.0] * 49, []),                         # not enough history
])
def test_reentry_depends_on_the_50_day_average(monkeypatch, closes, entered):
    t, log = _env(monkeypatch, 30000, plans={"comb": PLANS["comb"]})
    monkeypatch.setattr(b, "spy_closes", lambda stock, day: closes)
    feed(monkeypatch, live=15.0, now=at(17, 10, 5))
    b.tick(at(17, 10, 5), None, None, t, closed_before(), True)
    assert log["entered"] == entered


def test_no_reentry_without_spy_history_and_one_message(monkeypatch):
    t, log = _env(monkeypatch, 30000, plans={"comb": PLANS["comb"]})
    sent = []
    monkeypatch.setattr(b, "notify", lambda text: "COMB" in text and sent.append(text))

    def broken(stock, day):
        raise RuntimeError("no data")
    monkeypatch.setattr(b, "spy_closes", broken)
    feed(monkeypatch, live=15.0, now=at(17, 10, 5))
    st = b.tick(at(17, 10, 5), None, None, t, closed_before(), True)
    b.tick(at(17, 10, 6), None, None, t, st, True)
    assert log["entered"] == [] and len(sent) == 1 and "SPY" in sent[0]


def test_monday_entry_ignores_the_average(monkeypatch):
    t, log = _env(monkeypatch, 30000, plans={"comb": PLANS["comb"]})
    monkeypatch.setattr(b, "spy_closes", downtrend)
    feed(monkeypatch, live=15.0)
    b.tick(at(16, 10, 5), None, None, t, b.empty_state(), True)      # the first Comb of the week
    assert log["entered"] == [("comb", 10)]


def test_second_comb_on_the_same_monday_needs_the_trend(monkeypatch):
    t, log = _env(monkeypatch, 30000, plans={"comb": PLANS["comb"]})
    monkeypatch.setattr(b, "notify", lambda *_: None)
    monkeypatch.setattr(b, "spy_closes", downtrend)
    feed(monkeypatch, live=15.0)
    b.tick(at(16, 10, 5), None, None, t, closed_before(), True)      # Comb already traded today
    assert log["entered"] == []


def test_spy_closes_leaves_out_the_running_day():
    def bar(day, close):
        return type("Bar", (), {"timestamp": dt.datetime(2026, 11, day, tzinfo=b.ET), "close": close})()

    class Stock:
        def get_stock_bars(self, req):
            return type("R", (), {"data": {"SPY": [bar(13, 1.0), bar(16, 2.0), bar(17, 3.0)]}})()

    assert b.spy_closes(Stock(), dt.date(2026, 11, 17)) == [1.0, 2.0]



@pytest.mark.parametrize("closes,entered", [([700.0] * 49 + [600.0], []), ([600.0] * 49 + [700.0], [("comb", 10)])])
def test_first_comb_of_the_week_needs_the_trend(monkeypatch, closes, entered):
    t, log = _env(monkeypatch, 30000, plans={"comb": PLANS["comb"]})
    monkeypatch.setattr(b.config, "SPREAD_COMB_TREND_FIRST", True)
    monkeypatch.setattr(b, "notify", lambda *_: None)
    monkeypatch.setattr(b, "spy_closes", lambda stock, day: closes)
    feed(monkeypatch, live=15.0)
    b.tick(at(16, 10, 5), None, None, t, b.empty_state(), True)
    assert log["entered"] == entered
