from unittest.mock import Mock
from notifications.news_risk_digest import format_risk_digest
from notifications import news_risk_scheduler as scheduler

def row(symbol="BTCUSDT", shock=True):
    return {"symbol": symbol, "market": "futures", "timeframe": "1h",
            "evidence": {"market_context": {"price_shock_candidate": shock, "return_1_candle_pct": -4.2},
                         "sources": [{"headline": "<script>untrusted</script>", "risk_candidates": []}]},
            "model_output": {"bias": "short", "confidence": 90}}

def test_digest_is_html_safe_observation_only_and_bounded():
    text = format_risk_digest([row(), row(), row("ETHUSDT"), row("SOLUSDT"), row("XRPUSDT")])
    assert text.count("BTCUSDT") == 1
    assert "XRPUSDT" not in text
    assert "&lt;script&gt;untrusted&lt;/script&gt;" in text
    assert "<script>" not in text
    assert "Execution: NOT AUTHORIZED" in text
    assert "Actual liquidation: Unknown" in text
    assert format_risk_digest([row(shock=False)]) is None

def test_scheduler_disabled_by_default_and_explicit_gate(monkeypatch):
    monkeypatch.delenv(scheduler.FLAG, raising=False)
    fetch = Mock(return_value=[row()])
    monkeypatch.setattr(scheduler, "get_news_risk_digest_candidates", fetch)
    db = Mock()
    assert scheduler.queue_risk_digest(db, 3700) is False
    monkeypatch.setenv(scheduler.FLAG, "1")
    monkeypatch.setattr(scheduler, "risk_delivery_enabled", Mock(return_value=True))
    monkeypatch.setattr(scheduler, "is_telegram_delivery_authorized", Mock(return_value=False))
    assert scheduler.queue_risk_digest(db, 3700) is False
    fetch.assert_not_called()
    db.enqueue_telegram_outbox_event.assert_not_called()

def test_scheduler_uses_hourly_durable_key_and_fresh_input(monkeypatch):
    monkeypatch.setenv(scheduler.FLAG, "1")
    monkeypatch.setattr(scheduler, "risk_delivery_enabled", Mock(return_value=True))
    auth = Mock(return_value=True)
    fetch = Mock(return_value=[row()])
    monkeypatch.setattr(scheduler, "is_telegram_delivery_authorized", auth)
    monkeypatch.setattr(scheduler, "get_news_risk_digest_candidates", fetch)
    db = Mock()
    db.enqueue_telegram_outbox_event.return_value = True
    assert scheduler.queue_risk_digest(db, 3700) is True
    auth.assert_called_once_with(require_explicit_setting=True)
    fetch.assert_called_once_with(3600000, 3700000)
    kwargs = db.enqueue_telegram_outbox_event.call_args.kwargs
    assert kwargs["event_key"] == "news-risk-digest:1"
    assert kwargs["event_type"] == "operational"
    assert kwargs["deduplicate"] is True
    assert kwargs["payload"]["news_risk_expires_at"] == 4000


def test_scheduler_saved_opt_in_required(monkeypatch):
    monkeypatch.setenv(scheduler.FLAG, "1")
    monkeypatch.setattr(scheduler, "risk_delivery_enabled", Mock(return_value=False))
    monkeypatch.setattr(scheduler, "is_telegram_delivery_authorized", Mock(return_value=True))
    db = Mock()
    assert scheduler.queue_risk_digest(db, 3700) is False
    db.enqueue_telegram_outbox_event.assert_not_called()


def test_digest_reports_partial_bybit_observations_not_global_total():
    item = row()
    item["evidence"]["market_context"]["liquidation_evidence"] = {"status": "partial_observations", "observed_records": 2}
    text = format_risk_digest([item])
    assert "Actual liquidation: Unknown (global total)" in text
    assert "Bybit reported records (1h): 2.000; coverage unknown" in text


def test_digest_reports_dated_etf_flow_and_newer_unknown_day():
    item = row()
    item["evidence"]["market_context"]["etf_evidence"] = {"status":"provider_reported", "net_flow_usd":-1250000, "trading_day":"2026-12-03", "newer_unknown_day":True}
    text = format_risk_digest([item])
    assert "US spot ETF reported flow: -1250000.000 USD (2026-12-03); newer day unknown" in text
    assert "Execution: NOT AUTHORIZED" in text


def test_digest_keeps_exchange_net_flow_unknown_when_whale_observed():
    item = row()
    item["evidence"]["market_context"]["whale_evidence"] = {"status":"partial_observations","observed_records":2}
    text = format_risk_digest([item])
    assert "Whale Alert records (1h): 2.000; exchange net flow unknown" in text
    assert "Execution: NOT AUTHORIZED" in text


def test_digest_preserves_funding_precision_and_fusion_state():
    item = row()
    item["evidence"]["market_context"]["settled_funding_rate"] = 0.0001
    item["evidence"]["fusion"] = {"market_state":"price_and_volume_shock"}
    text = format_risk_digest([item])
    assert "Settled funding (decimal): 0.00010000" in text
    assert "Evidence assessment: price and volume shock" in text
    assert "Execution: NOT AUTHORIZED" in text
