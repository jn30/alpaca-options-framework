import pytest

import config


@pytest.fixture(autouse=True)
def both_strategies_enabled(monkeypatch):
    """Tests describe the bot with both strategies on, whatever config.py says today."""
    monkeypatch.setattr(config, "SPREAD_ENABLED", ("comb", "nectar"), raising=False)


@pytest.fixture(autouse=True)
def no_vix_network(monkeypatch):
    """No test reaches the real VIX source; tests of the rule replace this again."""
    import vix

    def offline(params):
        raise OSError("no network in tests")
    monkeypatch.setattr(vix, "_chart", offline)


@pytest.fixture(autouse=True)
def spec_books(monkeypatch):
    """Tests use the spec books (5,000 / 25,000 $), whatever the live account's books are."""
    monkeypatch.setattr(config, "SPREAD_BOOKS", {"nectar": 5000.0, "comb": 25000.0})


@pytest.fixture(autouse=True)
def spec_nectar_caps(monkeypatch):
    """Tests use the spec Nectar caps (1,000 $, 10 contracts) unless they set the account share."""
    monkeypatch.setattr(config, "SPREAD_NECTAR_MAX_RISK_FRAC", None, raising=False)


@pytest.fixture(autouse=True)
def reentry_rules_on(monkeypatch):
    """The re-entry rules are tested with the switch on; the live default is off (one trade a week)."""
    monkeypatch.setattr(config, "SPREAD_COMB_REENTRY", True, raising=False)


@pytest.fixture(autouse=True)
def first_entry_without_trend(monkeypatch):
    """Tests of the other rules enter without SPY history; the trend test turns this on."""
    monkeypatch.setattr(config, "SPREAD_COMB_TREND_FIRST", False, raising=False)
