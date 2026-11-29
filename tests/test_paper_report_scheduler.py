import logging
from types import SimpleNamespace
from unittest.mock import Mock

from paper.report_scheduler import PaperReportScheduler, queue_current_hour
from run_all import build_processes


def test_report_scheduler_runs_without_retailbot2_worker():
    processes = build_processes({
        "PAPER_REPORT_ENABLED": "1",
        "RETAILBOT2_OUTBOX_WORKER_ENABLED": "1",
        "RETAILBOT2_ALLOW_TELEGRAM_DELIVERY": "1",
    })
    assert "paper_report" in processes
    assert "retailbot2" not in processes
    assert "paper_report" not in build_processes({"PAPER_REPORT_ENABLED": "1"})


def test_scheduler_uses_hourly_idempotent_key_and_delivery_gate(monkeypatch):
    database = Mock()
    monkeypatch.setattr("paper.report_scheduler.format_paper_report", lambda: "Paper report")
    monkeypatch.setenv("TELEGRAM_DELIVERY_ENABLED", "0")
    monkeypatch.delenv("RETAILBOT2_ALLOW_TELEGRAM_DELIVERY", raising=False)
    assert not queue_current_hour(database, 3607)
    database.enqueue_telegram_outbox_event.assert_not_called()

    monkeypatch.setenv("RETAILBOT2_ALLOW_TELEGRAM_DELIVERY", "1")
    assert queue_current_hour(database, 3607)
    assert queue_current_hour(database, 3700)
    assert database.enqueue_telegram_outbox_event.call_count == 2
    for call in database.enqueue_telegram_outbox_event.call_args_list:
        assert call.kwargs == {
            "event_key": "paper-performance:1",
            "event_type": "operational",
            "payload": {"text": "Paper report"},
            "deduplicate": True,
        }


def test_scheduler_backs_off_on_gate_rejection_without_rebuild_or_warning_storm(monkeypatch, caplog):
    database = Mock()
    database.config = SimpleNamespace(db_name="crypto_signals", observation_only=False)
    build_report = Mock(return_value="Paper report")
    monkeypatch.setattr("paper.report_scheduler.format_paper_report", build_report)
    monkeypatch.setenv("RETAILBOT2_ALLOW_TELEGRAM_DELIVERY", "1")
    monkeypatch.delenv("RETAILBOT2_OUTBOX_ENQUEUE_ENABLED", raising=False)
    monkeypatch.delenv("RETAILBOT2_PRODUCTION_ENQUEUE_ENABLED", raising=False)

    scheduler = PaperReportScheduler()
    with caplog.at_level(logging.WARNING, logger="paper.report_scheduler"):
        # Hour 1 (3600..7199): blocked on outbox_enqueue_disabled -> logs once, no report rebuild.
        assert not scheduler.step(database, 3600)
        for ts in range(3630, 4200, 30):
            assert not scheduler.step(database, ts)
        # At +10 min (4200), still blocked by same reason -> no duplicate warning.
        assert not scheduler.step(database, 4200)
        assert build_report.call_count == 0
        assert len([r for r in caplog.records if r.levelno == logging.WARNING]) == 1

        # Change gate state to production_enqueue_disabled at next 10m retry (4800) -> logs once for new reason.
        monkeypatch.setenv("RETAILBOT2_OUTBOX_ENQUEUE_ENABLED", "1")
        assert not scheduler.step(database, 4800)
        assert len([r for r in caplog.records if r.levelno == logging.WARNING]) == 2
        assert "production_enqueue_disabled" in caplog.records[-1].message

        # At 7000 (<7200), retry sets backoff capped at next hour boundary (7200).
        for ts in range(4830, 7200, 30):
            assert not scheduler.step(database, ts)
        assert len([r for r in caplog.records if r.levelno == logging.WARNING]) == 2

        # At next hour boundary (7200), once gate opens, scheduler queues immediately without waiting 10m.
        monkeypatch.setenv("RETAILBOT2_PRODUCTION_ENQUEUE_ENABLED", "1")
        assert scheduler.step(database, 7200)
        assert build_report.call_count == 1
        database.enqueue_telegram_outbox_event.assert_called_once()
