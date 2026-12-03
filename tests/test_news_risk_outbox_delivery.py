from unittest.mock import Mock
import pytest
from paper import outbox_worker as ow

def worker_with_digest(attempts=1, expiry=2000):
    worker = ow.OutboxWorker(db_config={})
    worker.session_mgr = Mock()
    worker.session_mgr.check_lock_owned.return_value = True
    worker.session_mgr.claim_event.return_value = {
        "id": 42, "event_key": "news-risk-digest:1", "event_type": "operational",
        "claim_token": "test", "attempts": attempts,
        "payload": {"text": "MARKET RISK WATCH", "news_risk_expires_at": expiry},
    }
    return worker

@pytest.mark.parametrize("flag,authorized,attempts,expiry", [
    ("0", True, 1, 2000), ("1", False, 1, 2000),
    ("1", True, 1, 1000), ("1", True, 2, 2000),
    ("1", True, 1, None),
])
def test_risk_digest_rejected_before_transport(monkeypatch, flag, authorized, attempts, expiry):
    monkeypatch.setenv("NEWS_RISK_TELEGRAM_ENABLED", flag)
    monkeypatch.setattr(ow, "risk_delivery_enabled", Mock(return_value=flag == "1"))
    monkeypatch.setattr(ow.time, "time", lambda: 1000)
    monkeypatch.setattr(ow, "is_telegram_delivery_authorized", Mock(return_value=authorized))
    transport = Mock()
    monkeypatch.setattr(ow, "dispatch_event_via_subprocess", transport)
    worker = worker_with_digest(attempts, expiry)
    assert worker.process_one_event() is True
    transport.assert_not_called()
    worker.session_mgr.mark_dead.assert_called_once()
    worker.session_mgr.mark_sent.assert_not_called()

@pytest.mark.parametrize("outcome", [
    {"status": ow.STATUS_DELIVERY_UNKNOWN, "error": "timeout"},
    {"status": ow.STATUS_FAILED_CONFIRMED, "permanent": False, "retry_after": 10},
])
def test_risk_digest_single_attempt_even_after_failure(monkeypatch, outcome):
    monkeypatch.setenv("NEWS_RISK_TELEGRAM_ENABLED", "1")
    monkeypatch.setattr(ow, "risk_delivery_enabled", Mock(return_value=True))
    monkeypatch.setattr(ow.time, "time", lambda: 1000)
    monkeypatch.setattr(ow, "is_telegram_delivery_authorized", Mock(return_value=True))
    transport = Mock(return_value=outcome)
    monkeypatch.setattr(ow, "dispatch_event_via_subprocess", transport)
    worker = worker_with_digest()
    assert worker.process_one_event() is True
    transport.assert_called_once()
    worker.session_mgr.mark_dead.assert_called_once()
    worker.session_mgr.mark_retry.assert_not_called()
    worker.session_mgr.mark_sent.assert_not_called()


def test_saved_disable_blocks_queued_event(monkeypatch):
    monkeypatch.setenv("NEWS_RISK_TELEGRAM_ENABLED", "1")
    monkeypatch.setattr(ow, "risk_delivery_enabled", Mock(return_value=False))
    monkeypatch.setattr(ow, "is_telegram_delivery_authorized", Mock(return_value=True))
    transport = Mock()
    monkeypatch.setattr(ow, "dispatch_event_via_subprocess", transport)
    worker = worker_with_digest()
    assert worker.process_one_event() is True
    transport.assert_not_called()
    worker.session_mgr.mark_dead.assert_called_once()
