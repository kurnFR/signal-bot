"""Tests for WO-7: /api/backtest/strategies exposes RetailBot2 family names."""
from unittest.mock import patch

from fastapi.testclient import TestClient

from backtest.strategies.retail_death_trap import RETAILBOT2_STRATEGY_NAMES
from web.app import app


def _viewer_user():
    return {
        "id": 1,
        "username": "viewer01",
        "email": None,
        "role": "viewer",
        "is_active": 1,
        "must_change_password": 0,
    }


def test_backtest_strategies_exposes_retailbot2_strategy_names():
    client = TestClient(app, raise_server_exceptions=False)
    with patch("web.app.authenticate_request", return_value=_viewer_user()), \
         patch("web.auth.authenticate_request", return_value=_viewer_user()), \
         patch("web.routes.custom_strategy.load_custom_strategies"):
        resp = client.get("/api/backtest/strategies")
    assert resp.status_code == 200
    payload = resp.json()
    assert payload["retailbot2_strategy_names"] == sorted(RETAILBOT2_STRATEGY_NAMES)
    assert len(payload["retailbot2_strategy_names"]) == 16
