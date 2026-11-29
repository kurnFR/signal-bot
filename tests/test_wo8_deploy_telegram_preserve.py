"""Tests for WO-8: POST /api/paper/deploy preserves telegram_enabled/report_enabled when send_telegram is omitted."""
from unittest.mock import MagicMock, patch

from fastapi.testclient import TestClient

from paper.engine import set_paper_config
from web.app import app


def _trader_user():
    return {
        "id": 2,
        "username": "trader01",
        "email": None,
        "role": "trader",
        "is_active": 1,
        "must_change_password": 0,
    }


def _client():
    return TestClient(app, raise_server_exceptions=False)


def test_deploy_omitted_send_telegram_preserves_existing_preferences():
    client = _client()
    with patch("web.app.authenticate_request", return_value=_trader_user()), \
         patch("web.auth.authenticate_request", return_value=_trader_user()), \
         patch("web.routes.paper_routes.set_paper_config", return_value={"id": 10}) as mock_set, \
         patch("web.routes.paper_routes.sync_and_evaluate_paper_trading", return_value={"evaluated_configs": 1}):
        resp = client.post(
            "/api/paper/deploy",
            json={"symbol": "BTCUSDT", "market": "spot", "timeframe": "1h", "strategy_name": "confluence_ensemble_v1"},
        )

    assert resp.status_code == 200
    mock_set.assert_called_once()
    kwargs = mock_set.call_args.kwargs
    assert kwargs["is_active"] is True
    assert kwargs["telegram_enabled"] is None
    assert kwargs["report_enabled"] is None


def test_deploy_explicit_send_telegram_false_and_true():
    client = _client()
    with patch("web.app.authenticate_request", return_value=_trader_user()), \
         patch("web.auth.authenticate_request", return_value=_trader_user()), \
         patch("web.routes.paper_routes.set_paper_config", return_value={"id": 10}) as mock_set, \
         patch("web.routes.paper_routes.sync_and_evaluate_paper_trading", return_value={"evaluated_configs": 1}):
        resp_false = client.post(
            "/api/paper/deploy",
            json={
                "symbol": "BTCUSDT",
                "market": "spot",
                "timeframe": "1h",
                "strategy_name": "confluence_ensemble_v1",
                "send_telegram": False,
            },
        )
    assert resp_false.status_code == 200
    assert mock_set.call_args.kwargs["telegram_enabled"] is False
    assert mock_set.call_args.kwargs["report_enabled"] is True

    with patch("web.app.authenticate_request", return_value=_trader_user()), \
         patch("web.auth.authenticate_request", return_value=_trader_user()), \
         patch("web.routes.paper_routes.set_paper_config", return_value={"id": 10}) as mock_set, \
         patch("web.routes.paper_routes.sync_and_evaluate_paper_trading", return_value={"evaluated_configs": 1}), \
         patch("notifications.telegram_notifier.send_deployment_alert", return_value={"success": True}) as mock_alert:
        resp_true = client.post(
            "/api/paper/deploy",
            json={
                "symbol": "BTCUSDT",
                "market": "spot",
                "timeframe": "1h",
                "strategy_name": "confluence_ensemble_v1",
                "send_telegram": True,
            },
        )
    assert resp_true.status_code == 200
    assert mock_set.call_args.kwargs["telegram_enabled"] is True
    assert mock_set.call_args.kwargs["report_enabled"] is True
    mock_alert.assert_called_once()


def test_set_paper_config_preserves_telegram_and_report_when_none():
    conn = MagicMock()
    cur = MagicMock()
    cur.fetchone.return_value = {"id": 10, "telegram_enabled": 1, "report_enabled": 0}
    conn.cursor.return_value = cur
    pool = MagicMock()
    pool.get_connection.return_value = conn

    with patch("paper.engine.get_pool", return_value=pool):
        set_paper_config(
            "BTCUSDT",
            "spot",
            "1h",
            "confluence_ensemble_v1",
            is_active=True,
            telegram_enabled=None,
            report_enabled=None,
        )

    insert_sql = cur.execute.call_args_list[0].args[0]
    assert "ON DUPLICATE KEY UPDATE" in insert_sql
    assert "is_active = VALUES(is_active)" in insert_sql
    assert "telegram_enabled = VALUES(telegram_enabled)" not in insert_sql
    assert "report_enabled = VALUES(report_enabled)" not in insert_sql
