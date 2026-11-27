import datetime as dt
from types import SimpleNamespace

import pytest
from alpaca.data.models import OptionsSnapshot, Snapshot

import config
import data_logger as dl

ET = config.ET
DAY = dt.date(2026, 11, 30)


def at(hour, minute, second=0):
    return dt.datetime(DAY.year, DAY.month, DAY.day, hour, minute, second, tzinfo=ET)


def stock_snapshot(price=600.0):
    t = "2026-11-30T15:00:00Z"
    bar = {"t": t, "o": 598.0, "h": 601.0, "l": 597.0, "c": price, "v": 1000, "n": 10, "vw": 599.0}
    return Snapshot("SPY", {
        "latestTrade": {"t": t, "p": price, "s": 100, "x": "V", "i": 1, "c": []},
        "latestQuote": {"t": t, "bp": price - 0.01, "bs": 2, "ap": price + 0.01, "as": 3,
                        "bx": "V", "ax": "V", "c": []},
        "minuteBar": bar, "dailyBar": dict(bar, v=5_000_000),
        "prevDailyBar": dict(bar, c=595.0)})


def option_snapshot(symbol, bid=1.0, ask=1.1, iv=0.15, trade=True):
    t = "2026-11-30T14:59:00Z"
    raw = {"latestQuote": {"t": t, "bp": bid, "bs": 5, "ap": ask, "as": 7, "bx": "V", "ax": "V", "c": " "}}
    if trade:
        raw["latestTrade"] = {"t": t, "p": 1.05, "s": 1, "x": "V", "c": " "}
    if iv is not None:
        raw["impliedVolatility"] = iv
        raw["greeks"] = {"delta": -0.15, "gamma": 0.01, "theta": -0.2, "vega": 0.3, "rho": -0.05}
    return OptionsSnapshot(symbol, raw)


class Stock:
    def __init__(self, price=600.0):
        self.price = price

    def get_stock_snapshot(self, req):
        return {"SPY": stock_snapshot(self.price)}


class Opt:
    def __init__(self, chain=None, fail=False):
        self.chain = chain if chain is not None else {
            s: option_snapshot(s) for s in ("SPY261204P00580000", "SPY261204C00620000")}
        self.fail = fail
        self.requests = []

    def get_option_chain(self, req):
        self.requests.append(req)
        if self.fail:
            raise ConnectionError("down")
        return self.chain


class Trading:
    def __init__(self, open_days=(DAY,), close=dt.time(16, 0)):
        self.open_days, self.close = open_days, close

    def get_calendar(self, req):
        return [SimpleNamespace(date=d, open=dt.datetime.combine(d, dt.time(9, 30)),
                                close=dt.datetime.combine(d, self.close)) for d in self.open_days]


@pytest.fixture
def db(tmp_path):
    con = dl.connect(str(tmp_path / "sub" / "market.db"))
    yield con
    con.close()


def rows(db, sql):
    return db.execute(sql).fetchall()


def test_slot_rounds_down_to_the_interval():
    assert dl.slot_of(at(10, 7, 42), 5) == at(10, 5)


def test_tick_stores_underlying_and_every_contract(db):
    n = dl.tick(at(10, 0, 3), Stock(), Opt(), Trading(), db)
    assert n == 2
    u = rows(db, "SELECT * FROM underlying_snapshots")
    assert len(u) == 1
    assert (u[0]["symbol"], u[0]["price"], u[0]["bid"], u[0]["day_volume"], u[0]["prev_close"]) == \
           ("SPY", 600.0, 599.99, 5_000_000, 595.0)
    q = rows(db, "SELECT * FROM option_chain ORDER BY strike")
    assert [(r["expiry"], r["right"], r["strike"]) for r in q] == \
           [("2026-12-04", "P", 580.0), ("2026-12-04", "C", 620.0)]
    assert (q[0]["bid"], q[0]["ask"], q[0]["bid_size"], q[0]["ask_size"], q[0]["last"]) == (1.0, 1.1, 5, 7, 1.05)
    assert (q[0]["iv"], q[0]["delta"], q[0]["vega"]) == (0.15, -0.15, 0.3)
    assert q[0]["slot"] == "2026-11-30T15:00:00Z"
    assert q[0]["taken_at"] == "2026-11-30T15:00:03Z"
    assert q[0]["quote_at"] == "2026-11-30T14:59:00Z"


def test_missing_iv_greeks_and_trade_are_stored_as_null(db):
    chain = {"SPY261204P00580000": option_snapshot("SPY261204P00580000", iv=None, trade=False)}
    dl.tick(at(10, 0), Stock(), Opt(chain), Trading(), db)
    r = rows(db, "SELECT * FROM option_chain")[0]
    assert (r["iv"], r["delta"], r["last"], r["bid"]) == (None, None, None, 1.0)


def test_chain_request_covers_configured_expiries_and_strikes(db, monkeypatch):
    monkeypatch.setattr(config, "LOGGER_MAX_DTE", 45)
    monkeypatch.setattr(config, "LOGGER_STRIKE_PCT", 0.10)
    opt = Opt()
    dl.tick(at(10, 0), Stock(600.0), opt, Trading(), db)
    req = opt.requests[0]
    assert (req.underlying_symbol, req.expiration_date_gte, req.expiration_date_lte) == \
           ("SPY", DAY, DAY + dt.timedelta(days=45))
    assert (req.strike_price_gte, req.strike_price_lte) == (540.0, 660.0)


def test_each_slot_is_recorded_once(db):
    opt = Opt()
    dl.tick(at(10, 0), Stock(), opt, Trading(), db)
    assert dl.tick(at(10, 1), Stock(), opt, Trading(), db) is None
    assert len(opt.requests) == 1
    assert dl.tick(at(10, 5), Stock(), opt, Trading(), db) == 2
    assert rows(db, "SELECT COUNT(*) AS n FROM option_chain")[0]["n"] == 4


@pytest.mark.parametrize("now", [at(7, 30), at(9, 24), at(9, 30), at(16, 0), at(16, 14)])
def test_records_early_session_regular_session_and_the_quarter_hour_after_the_close(db, now):
    assert dl.tick(now, Stock(), Opt(), Trading(), db) == 2


@pytest.mark.parametrize("now", [at(7, 29), at(9, 25), at(9, 29), at(16, 15), at(18, 0)])
def test_nothing_is_recorded_outside_the_sessions(db, now):
    opt = Opt()
    assert dl.tick(now, Stock(), opt, Trading(), db) is None
    assert opt.requests == []


def test_half_day_ends_a_quarter_hour_after_the_early_close(db):
    half = Trading(close=dt.time(13, 0))
    assert dl.tick(at(13, 10), Stock(), Opt(), half, db) == 2
    assert dl.tick(at(13, 15), Stock(), Opt(), half, db) is None


@pytest.mark.parametrize("now", [at(8, 0), at(10, 0)])
def test_nothing_is_recorded_on_a_holiday(db, now):
    assert dl.tick(now, Stock(), Opt(), Trading(open_days=()), db) is None


def test_failed_fetch_leaves_nothing_behind_and_is_retried(db):
    with pytest.raises(ConnectionError):
        dl.tick(at(10, 0), Stock(), Opt(fail=True), Trading(), db)
    assert rows(db, "SELECT * FROM underlying_snapshots") == []
    assert dl.tick(at(10, 1), Stock(), Opt(), Trading(), db) == 2


def test_empty_chain_counts_as_failure(db):
    with pytest.raises(RuntimeError):
        dl.tick(at(10, 0), Stock(), Opt({}), Trading(), db)
    assert rows(db, "SELECT * FROM underlying_snapshots") == []


def test_alarm_once_after_three_failures_in_a_row():
    sent = []
    alarm = dl.Alarm(sent.append)
    for _ in range(5):
        alarm.failed(ConnectionError("down"))
    assert len(sent) == 1 and "ConnectionError" in sent[0]
    alarm.succeeded()
    assert len(sent) == 2                      # recovery message
    alarm.failed(ConnectionError("down"))
    assert len(sent) == 2                      # counter started over
