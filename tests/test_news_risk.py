from datetime import datetime, timedelta, timezone
from ai.news_risk import fresh_news, relevant_crypto, risk_categories

NOW = datetime(2026, 12, 3, tzinfo=timezone.utc)

def test_quantum_candidate_routes_across_symbols():
    event = {"headline": "Bitcoin quantum security concerns", "symbols": "BTC"}
    assert risk_categories(event["headline"]) == ["cryptography"]
    assert relevant_crypto(event, "ETH")

def test_normal_news_is_symbol_scoped():
    event = {"headline": "Bitcoin price rises", "symbols": " BTC "}
    assert relevant_crypto(event, "BTC")
    assert not relevant_crypto(event, "ETH")

def test_freshness_boundaries():
    assert fresh_news({"published_at": NOW - timedelta(hours=6)}, NOW)
    assert not fresh_news({"published_at": NOW - timedelta(hours=6, seconds=1)}, NOW)
    assert not fresh_news({"published_at": NOW + timedelta(seconds=1)}, NOW)
    assert not fresh_news({"published_at": "invalid"}, NOW)
    assert not fresh_news({}, NOW)
    assert fresh_news({"published_at": NOW.isoformat()}, NOW)

def test_closed_candle_freshness():
    from ai.news_risk import fresh_closed_candle
    assert fresh_closed_candle(0, "1m", 60000)
    assert not fresh_closed_candle(0, "1m", 59999)
    assert fresh_closed_candle(0, "1m", 239999)
    assert not fresh_closed_candle(0, "1m", 240000)
    assert not fresh_closed_candle(None, "1m", 60000)
    assert not fresh_closed_candle(0, "invalid", 60000)
    assert fresh_closed_candle(0, "1h", 3600000)
