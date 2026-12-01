"""
VIX rule for Comb (2026-12-01). The line is (1 + config.SPREAD_VIX_OUT) = 1.30 x
the last daily close before the Monday of the week a spread is entered.
- Exit: an open spread is closed when VIX is at or over the line, read from
  15:45 to 16:00 ET only.
- Re-entry (Tuesday-Friday): allowed only while VIX is under this week's line.

Alpaca does not give this account index data, so both values come from Yahoo
Finance's public chart endpoint (unofficial, no key). Its VIX quote runs about
15 minutes behind: at 15:45 the rule sees the value of about 15:30. A quote
older than MAX_AGE counts as missing: missing data closes nothing and opens no
re-entry.
"""
from __future__ import annotations

import datetime as dt
import json
import logging
import urllib.parse
import urllib.request
from typing import Optional

import config

logger = logging.getLogger("spread_bot.vix")

URL = "https://query1.finance.yahoo.com/v8/finance/chart/%5EVIX"
FROM, TO = dt.time(15, 45), dt.time(16, 0)
MAX_AGE = dt.timedelta(minutes=20)      # the delayed quote is ~15 minutes old
MAX_REF_GAP = dt.timedelta(days=7)      # the reference close must be from the week before


def _chart(params: dict) -> dict:
    req = urllib.request.Request(f"{URL}?{urllib.parse.urlencode(params)}",
                                 headers={"User-Agent": "Mozilla/5.0"})
    with urllib.request.urlopen(req, timeout=10) as resp:
        return json.load(resp)["chart"]["result"][0]


def close_before(day: dt.date) -> Optional[float]:
    """Last daily VIX close strictly before `day`, or None."""
    def stamp(d: dt.date) -> int:
        return int(dt.datetime(d.year, d.month, d.day, tzinfo=dt.timezone.utc).timestamp())

    data = _chart({"interval": "1d", "period1": stamp(day - dt.timedelta(days=14)), "period2": stamp(day)})
    closes = {}
    for t, c in zip(data.get("timestamp") or [], data["indicators"]["quote"][0].get("close") or []):
        d = dt.datetime.fromtimestamp(t, config.ET).date()
        if c and day - MAX_REF_GAP <= d < day:
            closes[d] = float(c)
    return closes[max(closes)] if closes else None


def level(now: dt.datetime) -> Optional[float]:
    """Current VIX level, or None if there is none or it is older than MAX_AGE."""
    meta = _chart({"interval": "1d", "range": "1d"})["meta"]
    price, at = meta.get("regularMarketPrice"), meta.get("regularMarketTime")
    if not price or not at or now - dt.datetime.fromtimestamp(at, config.ET) > MAX_AGE:
        return None
    return float(price)


def read(entered: dt.date, now: dt.datetime) -> dict:
    """{"vix_out", "vix", "vix_ref", "vix_line"} for a trade entered on `entered`,
    or {"vix_out": False, "missing": True} if VIX cannot be read. "vix_out" is
    live >= (1 + SPREAD_VIX_OUT) x the last close before the Monday of the entry week."""
    monday = entered - dt.timedelta(days=entered.weekday())
    try:
        ref, vix = close_before(monday), level(now)
    except Exception as exc:
        logger.warning("VIX not readable: %s", exc)
        ref = vix = None
    if not ref or not vix:
        return {"vix_out": False, "missing": True}
    ref = round(ref, 2)
    vix = round(vix, 2)
    line = ref * (1.0 + config.SPREAD_VIX_OUT)
    return {"vix_out": vix >= line - 1e-9, "vix": vix, "vix_ref": ref, "vix_line": round(line, 2)}


def vix_out(entered: dt.date, now: dt.datetime) -> dict:
    """The exit rule: `read`, but only on weekdays from 15:45 to 16:00 ET; VIX is
    not touched outside that window. `now` is in ET."""
    if now.weekday() > 4 or not (FROM <= now.time() < TO):
        return {"vix_out": False}
    return read(entered, now)
