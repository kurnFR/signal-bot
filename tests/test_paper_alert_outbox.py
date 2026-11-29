"""Tests for routing paper trading entry/close alerts through the Telegram outbox (WO-5)."""
import json
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

import pandas as pd

from notifications import telegram_notifier
from paper import engine as pe
from paper.outbox_worker import OutboxWorker


def _make_fake_pool(captured_enqueues):
    conn = MagicMock()
    cur = MagicMock()
    cur.fetchone.return_value = ("signal_bot_test",)

    def execute_side_effect(sql, params=None):
        if "SELECT DATABASE()" in sql:
            cur.fetchone.return_value = ("signal_bot_test",)
        elif "INSERT INTO telegram_outbox" in sql:
            captured_enqueues.append((sql, params))

    cur.execute.side_effect = execute_side_effect
    conn.cursor.return_value = cur
    pool = MagicMock()
    pool.get_connection.return_value = conn
    return pool


def test_entry_alert_enqueues_via_outbox_with_no_network_send(monkeypatch):
    monkeypatch.setenv("OUTBOX_ENQUEUE_ENABLED", "1")
    captured_enqueues = []
    fake_pool = _make_fake_pool(captured_enqueues)

    order = {
        "id": 42,
        "position_id": 99,
        "symbol": "BTCUSDT",
        "market": "spot",
        "timeframe": "1h",
        "strategy_name": "BB_REV",
        "direction": "LONG",
        "requested_entry_price": 64000.0,
        "stop_loss": 62000.0,
        "take_profit": 68000.0,
        "atr_at_signal": 500.0,
        "ml_probability": 0.8,
        "ml_model_id": "m1",
    }
    expected_text = telegram_notifier.format_signal_alert_message(
        symbol="BTCUSDT",
        market="spot",
        timeframe="1h",
        strategy_name="trend_ema_v1",
        direction="LONG",
        entry_price=64000.0,
        stop_loss=62000.0,
        take_profit=68000.0,
        initial_risk=2000.0,
        atr=500.0,
        ml_probability=0.8,
        ml_threshold=0.7,
        ml_model_id="m1",
        exit_mode="Dynamic",
    )

    with patch("config.MYSQL_CONFIG", {"database": "signal_bot_test"}), \
         patch.object(pe, "get_pool", return_value=fake_pool), \
         patch("notifications.telegram_notifier.send_telegram_message") as mock_http_send, \
         patch("notifications.telegram_notifier.send_signal_alert") as mock_direct_alert:
        pe._send_paper_entry_alert(order, ml_threshold=0.7)

    mock_http_send.assert_not_called()
    mock_direct_alert.assert_not_called()
    assert len(captured_enqueues) == 1
    _sql, params = captured_enqueues[0]
    trade_id, event_key, event_type, payload_json = params
    assert trade_id == 99
    assert event_key == "paper-entry:42"
    assert event_type == "operational"
    payload = json.loads(payload_json)
    assert payload["text"].splitlines()[:3] == expected_text.splitlines()[:3]
    assert "NEW TRADING SIGNAL: BTCUSDT (LONG)" in payload["text"]


def test_close_alert_enqueues_via_outbox_with_no_network_send(monkeypatch):
    monkeypatch.setenv("OUTBOX_ENQUEUE_ENABLED", "1")
    captured_enqueues = []

    conn_close = MagicMock()
    cur_close = MagicMock()
    cur_close.rowcount = 1
    cur_close.fetchone.return_value = None
    conn_close.cursor.return_value = cur_close

    conn_cfg = MagicMock()
    cur_cfg = MagicMock()
    cur_cfg.fetchone.return_value = {"telegram_enabled": 1}
    conn_cfg.cursor.return_value = cur_cfg

    conn_outbox = MagicMock()
    cur_outbox = MagicMock()

    def outbox_exec(sql, params=None):
        if "SELECT DATABASE()" in sql:
            cur_outbox.fetchone.return_value = ("signal_bot_test",)
        elif "INSERT INTO telegram_outbox" in sql:
            captured_enqueues.append((sql, params))

    cur_outbox.execute.side_effect = outbox_exec
    conn_outbox.cursor.return_value = cur_outbox

    pool = MagicMock()
    pool.get_connection.side_effect = [conn_close, conn_cfg, conn_outbox]

    pos = {
        "id": 501,
        "status": "OPEN",
        "config_id": 22,
        "symbol": "ETHUSDT",
        "market": "spot",
        "timeframe": "1h",
        "strategy_name": "BB_REV",
        "direction": "LONG",
        "entry_time": 1_700_000_000_000,
        "entry_price": 2000.0,
        "stop_loss": 1950.0,
        "current_stop": 1950.0,
        "take_profit": 2100.0,
        "initial_risk": 50.0,
        "stop_distance": 50.0,
        "allocated_capital": 5000.0,
        "risk_per_trade_pct": 1.0,
        "notional_value": 2000.0,
        "quantity": 1.0,
        "entry_fee": 0.2,
        "risk_amount": 50.0,
        "holding_bars": 4,
    }

    with patch("config.MYSQL_CONFIG", {"database": "signal_bot_test"}), \
         patch.object(pe, "get_pool", return_value=pool), \
         patch("notifications.telegram_notifier.send_telegram_message") as mock_http_send, \
         patch("notifications.telegram_notifier.send_trade_close_alert") as mock_direct_close:
        closed = pe.close_position_in_db(pos, 2100.0, 1_700_003_600_000, "TP")

    assert closed is True
    mock_http_send.assert_not_called()
    mock_direct_close.assert_not_called()
    assert len(captured_enqueues) == 1
    _sql, params = captured_enqueues[0]
    trade_id, event_key, event_type, payload_json = params
    assert trade_id == 501
    assert event_key == "paper-exit:501"
    assert event_type == "operational"
    payload = json.loads(payload_json)
    assert "PROFIT TARGET HIT" in payload["text"]
    assert "ETHUSDT" in payload["text"]


def test_telegram_enabled_false_skips_entry_and_close_outbox_enqueue(monkeypatch):
    monkeypatch.setenv("OUTBOX_ENQUEUE_ENABLED", "1")
    entry_candle_time = 1_699_999_200_000
    candle_open_time = entry_candle_time - 3_600_000
    cfg = {
        "id": 22,
        "is_active": True,
        "symbol": "ETHUSDT",
        "market": "spot",
        "timeframe": "1h",
        "strategy_name": "BB_REV",
        "allocated_capital": 5000.0,
        "risk_per_trade_pct": 1.0,
        "ml_model_id": None,
        "ml_generator_model_id": None,
        "telegram_enabled": False,
        "strategy_params": None,
    }
    df = pd.DataFrame(
        [
            {
                "open_time": candle_open_time - (59 - i) * 3_600_000,
                "close_time": candle_open_time - (58 - i) * 3_600_000 - 1,
                "open": 100.0,
                "high": 102.0,
                "low": 99.0,
                "close": 101.0,
                "volume": 500.0,
                "atr": 1.0,
            }
            for i in range(60)
        ]
    )
    open_candle = {
        "open_time": entry_candle_time,
        "open": 101.0,
        "high": 102.0,
        "low": 100.0,
        "close": 101.5,
        "volume": 10.0,
    }
    sim_trade = {
        "signal_open_time": candle_open_time,
        "entry_time": entry_candle_time,
        "direction": "LONG",
        "entry_price": 101.0,
        "stop_loss": 99.0,
        "take_profit": 105.0,
        "atr_at_signal": 1.0,
    }
    created_order = {
        "id": 77,
        "status": "PENDING",
        "entry_time": entry_candle_time,
        "symbol": "ETHUSDT",
        "market": "spot",
        "timeframe": "1h",
        "strategy_name": "BB_REV",
        "direction": "LONG",
        "requested_entry_price": 101.0,
        "stop_loss": 99.0,
        "take_profit": 105.0,
        "atr_at_signal": 1.0,
    }

    conn = MagicMock()
    cur = MagicMock()
    cur.rowcount = 1
    def _exec(sql, params=None):
        if "telegram_enabled" in sql:
            cur.fetchone.return_value = {"telegram_enabled": 0}
        else:
            cur.fetchone.return_value = None
    cur.execute.side_effect = _exec
    conn.cursor.return_value = cur
    pool = MagicMock()
    pool.get_connection.return_value = conn

    with patch.object(pe.time, "time", return_value=(entry_candle_time + 10_000) / 1000.0), \
         patch.object(pe, "get_paper_configs", return_value=[cfg]), \
         patch.object(pe, "_process_pending_paper_orders", return_value={"filled": 0, "expired": 0, "rejected": 0}), \
         patch.object(pe, "get_active_positions", return_value=[]), \
         patch.object(pe, "fetch_ohlcv_with_features_df", return_value=df), \
         patch.object(pe, "fetch_latest_open_candle", return_value=open_candle), \
         patch.object(pe, "_signal_already_traded", return_value=False), \
         patch("paper.circuit_breaker.check_circuit_breakers", return_value=(True, "ok")), \
         patch.object(pe, "paper_strategy_registry", return_value={"BB_REV": lambda _df, _p: [sim_trade]}), \
         patch.object(pe, "create_pending_order", return_value=created_order), \
         patch.object(pe, "fill_pending_order", return_value={"status": "filled"}), \
         patch.object(pe, "_enqueue_paper_telegram_alert") as mock_enqueue, \
         patch.object(pe, "get_pool", return_value=pool):
        res = pe._sync_and_evaluate_paper_trading_impl()
        assert res["orders_filled"] == 1
        mock_enqueue.assert_not_called()

        closed = pe.close_position_in_db(
            {
                "id": 501,
                "status": "OPEN",
                "config_id": 22,
                "symbol": "ETHUSDT",
                "market": "spot",
                "timeframe": "1h",
                "strategy_name": "BB_REV",
                "direction": "LONG",
                "entry_time": entry_candle_time,
                "entry_price": 101.0,
                "stop_loss": 99.0,
                "current_stop": 99.0,
                "take_profit": 105.0,
                "initial_risk": 2.0,
                "stop_distance": 2.0,
                "allocated_capital": 5000.0,
                "risk_per_trade_pct": 1.0,
                "notional_value": 101.0,
                "quantity": 1.0,
                "entry_fee": 0.1,
                "risk_amount": 50.0,
                "holding_bars": 2,
            },
            105.0,
            entry_candle_time + 3_600_000,
            "TP",
        )
        assert closed is True
        mock_enqueue.assert_not_called()


def test_outbox_worker_renders_paper_operational_alert_text():
    worker = OutboxWorker.__new__(OutboxWorker)
    text = worker.format_event_text(
        {
            "id": 1,
            "event_type": "operational",
            "trade_id": 99,
            "payload": {"text": "🟢 <b>NEW TRADING SIGNAL: BTCUSDT (LONG)</b>"},
        }
    )
    assert text == "🟢 <b>NEW TRADING SIGNAL: BTCUSDT (LONG)</b>"
