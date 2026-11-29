"""Paper Telegram alerts: outbox when authorized, direct send when the enqueue gate
is closed (never silently dropped), and deprecated gate env names still honored."""
import logging
from unittest.mock import MagicMock, patch

import pytest

import paper.engine as pe
import paper.outbox_store as ob

NEW_NAMES = ("OUTBOX_ENQUEUE_ENABLED", "PRODUCTION_OUTBOX_ENQUEUE_ENABLED")
LEGACY_NAMES = ("RETAILBOT2_OUTBOX_ENQUEUE_ENABLED", "RETAILBOT2_PRODUCTION_ENQUEUE_ENABLED")


@pytest.fixture(autouse=True)
def clean_gate_env(monkeypatch):
    for name in NEW_NAMES + LEGACY_NAMES:
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setattr(ob, "_legacy_gate_warned", set())


def _alert(text="hello"):
    return pe._enqueue_paper_telegram_alert("paper-exit:7", text, trade_id=7)


def test_gate_closed_falls_back_to_direct_send_without_touching_the_outbox():
    with patch("config.MYSQL_CONFIG", {"database": "crypto_signals"}), \
         patch.object(pe, "get_pool", side_effect=AssertionError("outbox must not be used")), \
         patch("notifications.telegram_notifier.send_telegram_message", return_value={"success": True}) as send:
        assert _alert("trade closed") is True
    send.assert_called_once_with("trade closed")


def test_fallback_reports_failure_when_delivery_is_suppressed():
    suppressed = {"success": False, "suppressed": True, "error": "disabled"}
    with patch("config.MYSQL_CONFIG", {"database": "crypto_signals"}), \
         patch("notifications.telegram_notifier.send_telegram_message", return_value=suppressed):
        assert _alert() is False


def test_gate_open_uses_the_outbox_and_never_sends_directly(monkeypatch):
    monkeypatch.setenv("OUTBOX_ENQUEUE_ENABLED", "1")
    with patch("config.MYSQL_CONFIG", {"database": "signal_bot_test"}), \
         patch.object(pe, "get_pool", return_value=MagicMock()), \
         patch.object(ob.OutboxStore, "enqueue_telegram_outbox_event", return_value=True) as enqueue, \
         patch("notifications.telegram_notifier.send_telegram_message") as send:
        assert _alert() is True
    enqueue.assert_called_once()
    send.assert_not_called()


def test_duplicate_enqueue_does_not_double_send(monkeypatch):
    monkeypatch.setenv("OUTBOX_ENQUEUE_ENABLED", "1")
    with patch("config.MYSQL_CONFIG", {"database": "signal_bot_test"}), \
         patch.object(pe, "get_pool", return_value=MagicMock()), \
         patch.object(ob.OutboxStore, "enqueue_telegram_outbox_event", return_value=False), \
         patch("notifications.telegram_notifier.send_telegram_message") as send:
        assert _alert() is False
    send.assert_not_called()


def test_production_database_needs_both_gates_so_alerts_fall_back(monkeypatch):
    monkeypatch.setenv("OUTBOX_ENQUEUE_ENABLED", "1")  # production flag still unset
    status = ob.get_outbox_enqueue_gate_status(database="crypto_signals")
    assert status["enqueue_blocked_reason"] == "production_enqueue_disabled"
    with patch("config.MYSQL_CONFIG", {"database": "crypto_signals"}), \
         patch("notifications.telegram_notifier.send_telegram_message", return_value={"success": True}) as send:
        assert _alert() is True
    send.assert_called_once()


# -- deprecated gate names -------------------------------------------------
def test_legacy_names_are_still_honored(monkeypatch, caplog):
    monkeypatch.setenv("RETAILBOT2_OUTBOX_ENQUEUE_ENABLED", "1")
    monkeypatch.setenv("RETAILBOT2_PRODUCTION_ENQUEUE_ENABLED", "1")
    with caplog.at_level(logging.WARNING, logger="retailbot2.auth"):
        status = ob.get_outbox_enqueue_gate_status(database="crypto_signals")
        ob.get_outbox_enqueue_gate_status(database="crypto_signals")
    assert status == {"outbox_enqueue_enabled": True, "production_enqueue_enabled": True,
                      "enqueue_blocked_reason": None}
    assert sum("deprecated" in r.message for r in caplog.records) == 2  # one warning per legacy name


def test_new_name_wins_over_legacy_even_when_it_disables(monkeypatch):
    monkeypatch.setenv("RETAILBOT2_OUTBOX_ENQUEUE_ENABLED", "1")
    monkeypatch.setenv("OUTBOX_ENQUEUE_ENABLED", "0")
    status = ob.get_outbox_enqueue_gate_status(database="signal_bot_test")
    assert status["outbox_enqueue_enabled"] is False
    assert status["enqueue_blocked_reason"] == "outbox_enqueue_disabled"


@pytest.mark.parametrize("value", ["", "true", "yes", "2", "0", " 0 "])
def test_legacy_names_stay_fail_closed_for_non_one_values(monkeypatch, value):
    monkeypatch.setenv("RETAILBOT2_OUTBOX_ENQUEUE_ENABLED", value)
    assert ob.get_outbox_enqueue_gate_status(database="signal_bot_test")["outbox_enqueue_enabled"] is False


def test_nothing_set_is_closed():
    status = ob.get_outbox_enqueue_gate_status(database="signal_bot_test")
    assert status["outbox_enqueue_enabled"] is False
    assert status["enqueue_blocked_reason"] == "outbox_enqueue_disabled"
