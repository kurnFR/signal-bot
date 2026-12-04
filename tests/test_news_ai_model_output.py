import json
import pytest
from ai.news_strategy_engine import parse_model_output

VALID = {"bias": "short", "confidence": 85, "time_horizon": "intraday",
         "trade_timing": "wait_for_reaction", "reasoning": "Risk candidate",
         "invalidation_condition": "Evidence disproved"}

@pytest.mark.parametrize("field,value", [
    ("confidence", True), ("confidence", 85.5), ("confidence", "85"),
    ("confidence", -1), ("confidence", 101), ("bias", []),
    ("bias", "buy"), ("time_horizon", {}), ("trade_timing", "unknown"),
])
def test_malformed_fields_rejected(field, value):
    assert parse_model_output(json.dumps({**VALID, field: value})) is None

def test_valid_response():
    assert parse_model_output(json.dumps(VALID)) == VALID

@pytest.mark.parametrize("payload", ["[]", "null", "42", "invalid JSON"])
def test_non_object_response_rejected(payload):
    assert parse_model_output(payload) is None


def test_funding_context_uses_bounded_settled_history(monkeypatch):
    from ai import news_strategy_engine as engine
    as_of = 100_000_000
    def fetch(symbol, start, end):
        assert (symbol, start, end) == ("BTCUSDT", as_of - 43_200_000, as_of)
        return [(as_of - 1000, 100.0, 0.0001)]
    monkeypatch.setattr(engine, "fetch_settled_funding_events", fetch)
    monkeypatch.setattr(engine.time, "time", lambda: 100001.0)
    assert engine._funding_context("BTCUSDT", as_of) == {
        "settled_funding_rate": 0.0001, "settled_funding_event_ms": as_of - 1000,
        "funding_age_seconds": 1.0, "settled_funding_mark_price": 100.0,
        "funding_read_completed_ms": 100001000, "funding_ingestion_time_known": False,
    }

def test_funding_context_missing_or_failed_is_unknown(monkeypatch):
    from ai import news_strategy_engine as engine
    monkeypatch.setattr(engine, "fetch_settled_funding_events", lambda *args: [])
    assert engine._funding_context("BTCUSDT", 100_000_000)["settled_funding_rate"] is None
    def fail(*args):
        raise RuntimeError("offline")
    monkeypatch.setattr(engine, "fetch_settled_funding_events", fail)
    assert engine._funding_context("BTCUSDT", 100_000_000)["settled_funding_event_ms"] is None
