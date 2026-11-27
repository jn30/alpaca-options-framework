import datetime as dt

import pytest

import config
import data_logger as dl
import delta_report as rep
import spread_rules as rules

MONDAY = dt.date(2026, 11, 30)
FRIDAY = "2026-12-04"            # nearest Friday 3-11 days out from MONDAY is 4 or 11 -> rules pick it
SPOT = 700.0


@pytest.fixture(autouse=True)
def comb_settings(monkeypatch):
    for k, v in {"SPREAD_ENTRY_TIME": "10:00", "SPREAD_ENTRY_END": "15:00", "SPREAD_COMB_DELTA": 0.15,
                 "SPREAD_COMB_IV": 0.18, "SPREAD_COMB_WIDTH": 10.0}.items():
        monkeypatch.setattr(config, k, v)


@pytest.fixture
def db(tmp_path):
    con = dl.connect(str(tmp_path / "market.db"))
    yield con
    con.close()


def record(db, slot, spot=SPOT, expiry=FRIDAY, puts=None):
    """puts = {strike: (bid, ask, delta, iv)}; default: every strike 640..705, delta falling with distance."""
    if puts is None:
        puts = {k: (1.0, 1.2, None if k > spot else -round(0.5 - (spot - k) * 0.01, 2), 0.30)
                for k in range(660, 706)}
    with db:
        db.execute("INSERT INTO underlying_snapshots (slot, symbol, taken_at, price) VALUES (?, 'SPY', ?, ?)",
                   (slot, slot, spot))
        for strike, (bid, ask, delta, iv) in puts.items():
            sym = f"SPY{expiry[2:4]}{expiry[5:7]}{expiry[8:]}P{int(strike * 1000):08d}"
            cid = dl._contract_id(db, sym, "SPY")
            db.execute("INSERT INTO option_snapshots (slot, contract_id, taken_at, bid, ask, delta, iv) "
                       "VALUES (?, ?, ?, ?, ?, ?, ?)", (slot, cid, slot, bid, ask, delta, iv))


def test_compares_the_bots_strike_with_the_markets_delta_strike(db):
    record(db, "2026-11-30T15:00:00Z")                      # 10:00 ET
    [row] = rep.compare(db)
    years = (dt.datetime(2026, 12, 4, 16, 0) - dt.datetime(2026, 11, 30, 10, 0)).total_seconds() / (365 * 86400)
    bot = rules.comb_short_strike([float(k) for k in range(660, 706)], SPOT, years, 0.15, 0.18)
    assert (row["date"], row["time"], row["expiry"], row["spot"]) == (MONDAY, "10:00", FRIDAY, SPOT)
    assert row["bot"]["strike"] == bot
    assert row["bot"]["delta"] == -round(0.5 - (SPOT - bot) * 0.01, 2)
    assert row["market"]["strike"] == 665.0                 # delta -0.15
    assert row["bot"]["iv"] == 0.30


def test_spread_credit_is_the_mid_difference_to_the_long_put(db):
    puts = {665: (2.0, 2.2, -0.15, 0.3), 655: (0.9, 1.1, -0.08, 0.3), 690: (5.0, 5.2, -0.35, 0.3)}
    record(db, "2026-11-30T15:00:00Z", puts=puts)
    [row] = rep.compare(db)
    assert row["market"]["credit"] == pytest.approx(1.10)


def test_credit_is_unknown_without_the_long_leg_or_a_quote(db):
    puts = {665: (2.0, 2.2, -0.15, 0.3), 690: (None, None, -0.35, 0.3), 680: (3.0, 3.2, -0.25, 0.3)}
    record(db, "2026-11-30T15:00:00Z", puts=puts)
    [row] = rep.compare(db)
    assert row["market"]["credit"] is None


def test_uses_the_first_snapshot_inside_the_entry_window(db):
    record(db, "2026-11-30T14:55:00Z", spot=690.0)          # 09:55 ET: too early
    record(db, "2026-11-30T15:05:00Z", spot=701.0)          # 10:05 ET
    record(db, "2026-11-30T15:10:00Z", spot=702.0)
    [row] = rep.compare(db)
    assert (row["time"], row["spot"]) == ("10:05", 701.0)


def test_only_mondays_unless_all_days_are_asked_for(db):
    record(db, "2026-11-27T15:00:00Z", expiry=FRIDAY)       # a Friday
    record(db, "2026-11-30T15:00:00Z")
    assert [r["date"] for r in rep.compare(db)] == [MONDAY]
    assert [r["date"] for r in rep.compare(db, all_days=True)] == [dt.date(2026, 11, 27), MONDAY]


def test_a_day_without_deltas_or_snapshots_in_the_window_is_left_out(db):
    record(db, "2026-11-30T15:00:00Z", puts={665: (2.0, 2.2, None, None)})
    record(db, "2026-12-07T13:00:00Z", expiry="2026-12-11")  # 08:00 ET only
    assert rep.compare(db) == []


def test_report_text(db):
    assert "keine" in rep.render([]).lower()
    record(db, "2026-11-30T15:00:00Z")
    text = rep.render(rep.compare(db))
    assert "2026-11-30" in text and "665" in text and "0.15" in text
