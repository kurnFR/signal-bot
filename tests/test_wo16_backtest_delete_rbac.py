"""Tests for WO-16: admin-only role matrix enforcement for DELETE /api/backtest/runs/{run_id}."""
from unittest.mock import patch

from fastapi.testclient import TestClient

from web.app import _role_allowed, app


def _user(role: str) -> dict:
    return {
        "id": 1 if role == "admin" else 2,
        "username": f"{role}01",
        "email": None,
        "role": role,
        "is_active": 1,
        "must_change_password": 0,
    }


def test_backtest_run_delete_is_admin_only_in_role_matrix():
    path = "/api/backtest/runs/42"
    assert _role_allowed("DELETE", path, "admin") is True
    assert _role_allowed("DELETE", path, "trader") is False
    assert _role_allowed("DELETE", path, "viewer") is False

    # Read access to persisted backtest run details stays open to authenticated roles.
    for role in ("admin", "trader", "viewer"):
        assert _role_allowed("GET", path, role) is True


def test_backtest_run_delete_blocked_at_middleware_for_non_admins():
    client = TestClient(app, raise_server_exceptions=False)
    for role in ("trader", "viewer"):
        with patch("web.app.authenticate_request", return_value=_user(role)):
            resp = client.delete("/api/backtest/runs/42")
        assert resp.status_code == 403
