from config import MARKETS, TIMEFRAMES, SUGGESTED_TIMEFRAMES


def test_every_market_has_a_suggested_timeframe():
    assert set(SUGGESTED_TIMEFRAMES) == set(MARKETS)


def test_suggestions_are_valid_timeframes_with_stats():
    for market, s in SUGGESTED_TIMEFRAMES.items():
        assert s["tf"] in TIMEFRAMES, market
        assert 0 <= s["tp"] <= 100, market
        assert isinstance(s["exp"], (int, float)), market
