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
