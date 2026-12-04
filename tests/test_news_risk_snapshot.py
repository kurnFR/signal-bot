from ai.news_risk_snapshot import build_risk_evaluation

EVENT = {"id": 1, "category": "crypto_news", "headline": "Bitcoin quantum concerns",
         "source": "rss_news", "url": "https://example.com/a",
         "published_at": "2026-12-03T12:00:00Z"}
CTX = {"candle_close_ms": 1800000000000, "price_shock_candidate": False,
       "volume_shock_candidate": False}
PARSED = {"bias": "neutral", "confidence": 20, "trade_timing": "wait_for_reaction"}

def test_neutral_crypto_is_durable_watch():
    snapshot = build_risk_evaluation("BTCUSDT", "spot", "1h", [EVENT], CTX, PARSED, 75)
    assert snapshot["status"] == "watch_only"
    assert snapshot["evidence"]["verification"] == "unverified"
    assert snapshot["evidence"]["fusion"]["ruleset"] == "news_evidence_fusion_v1"
    assert snapshot["evidence"]["fusion"]["claim_verified"] is False
    assert snapshot["evidence"]["fusion"]["execution_authorized"] is False
    assert snapshot["evidence"]["actual_liquidations"] is None
    assert snapshot["evidence"]["sources"][0]["risk_candidates"] == ["cryptography"]
    assert snapshot["model_output"]["bias"] == "neutral"

def test_stable_evaluation_identity():
    first = build_risk_evaluation("BTCUSDT", "spot", "1h", [EVENT], CTX, PARSED, 75)
    second = build_risk_evaluation("BTCUSDT", "spot", "1h", [EVENT], CTX, PARSED, 75)
    assert first["evaluation_key"] == second["evaluation_key"]
    assert first["evaluation_key"] != build_risk_evaluation("ETHUSDT", "spot", "1h", [EVENT], CTX, PARSED, 75)["evaluation_key"]

def test_missing_context_and_model_are_retained():
    assert build_risk_evaluation("BTCUSDT", "spot", "1h", [EVENT], None, PARSED, 75)["status"] == "market_data_unavailable"
    assert build_risk_evaluation("BTCUSDT", "spot", "1h", [EVENT], CTX, None, 75)["status"] == "model_output_unavailable"
