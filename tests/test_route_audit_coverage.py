"""State-changing routes must leave an audit entry.

1. A static guard: every POST/PUT/PATCH/DELETE route either audits or is on an explicit,
   reasoned exemption list (compute-only or session housekeeping). A NEW unaudited
   mutation fails this test; so does a stale exemption.
2. Behavior: the wallet, screener, master-data, promotion-policy, Telegram-test and ML
   retraining controls write the expected audit action on success, nothing on failure,
   and never log secrets.
"""
import ast
import glob
import re
from unittest.mock import MagicMock, patch

import pytest
from fastapi.testclient import TestClient

from web.app import app
from web.auth import require_admin

# (METHOD, path): why it is not audited.
EXEMPT = {
    ("POST", "/api/auth/ws-ticket"): "session housekeeping: short-lived websocket ticket",
    ("POST", "/api/auth/refresh"): "session housekeeping: token refresh",
    ("POST", "/api/backtest/run"): "compute only, no persisted configuration change",
    ("POST", "/api/backtest/walk-forward"): "compute only, no persisted configuration change",
    ("POST", "/api/backtest/run-all"): "compute only, no persisted configuration change",
    ("POST", "/api/backtest/ai-insight"): "read-style analysis",
    ("POST", "/api/custom-strategy/generate-ai"): "draft generation, nothing is saved",
    ("POST", "/api/custom-strategy/quick-test"): "compute only, nothing is saved",
    ("POST", "/api/ml/run-experiment"): "compute job; the resulting model is audited when deployed/deleted",
    ("POST", "/api/ml/generator/run-experiment"): "compute job; the resulting model is audited when deployed/deleted",
    ("POST", "/api/paper/sync"): "engine tick, no operator-visible state change",
}
AUDIT_PATTERN = re.compile(
    r"\blog_audit\(|\baudit\(|\b_audit\(|_write_required_audit\(|_commit_with_audit\(|_mutate_strategy\(")


def _unaudited_mutations():
    found = set()
    for path in sorted(glob.glob("web/routes/*.py")):
        source = open(path).read()
        tree = ast.parse(source)
        match = re.search(r'APIRouter\([^)]*prefix\s*=\s*["\']([^"\']*)["\']', source)
        prefix = match.group(1) if match else ""
        for node in ast.walk(tree):
            if not isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                continue
            for dec in node.decorator_list:
                if (isinstance(dec, ast.Call) and isinstance(dec.func, ast.Attribute)
                        and dec.func.attr in {"post", "put", "patch", "delete"}
                        and dec.args and isinstance(dec.args[0], ast.Constant)):
                    if not AUDIT_PATTERN.search(ast.get_source_segment(source, node) or ""):
                        found.add((dec.func.attr.upper(), prefix + dec.args[0].value))
    return found


def test_every_mutating_route_is_audited_or_explicitly_exempt():
    found = _unaudited_mutations()
    assert found - set(EXEMPT) == set(), (
        "state-changing route(s) without an audit entry; call web.route_audit.audit(...) "
        "or add a reasoned entry to EXEMPT: " + str(sorted(found - set(EXEMPT))))
    assert set(EXEMPT) - found == set(), "stale EXEMPT entries (route now audits or was removed): " + str(
        sorted(set(EXEMPT) - found))


# ---------------------------------------------------------------- behavior
@pytest.fixture()
def client():
    admin = {"id": 1, "username": "admin01", "email": None, "role": "admin", "is_active": 1, "must_change_password": 0}
    app.dependency_overrides[require_admin] = lambda: admin
    try:
        with patch("web.app.authenticate_request", return_value=admin), \
             patch("web.route_audit.log_audit") as audit_mock:
            c = TestClient(app, raise_server_exceptions=False)
            c.audit = audit_mock
            yield c
    finally:
        app.dependency_overrides.pop(require_admin, None)


def _actions(client):
    return [call.args[0] for call in client.audit.call_args_list]


def _details(client, action):
    return next(call.args[3] for call in client.audit.call_args_list if call.args[0] == action)


ADDRESS = "0x" + "ab" * 20


@pytest.fixture()
def wallet_store():
    store = MagicMock()
    store.get_settings.return_value = {"birdeye_api_key": "old-key", "enabled": True}
    with patch("web.routes.wallet_routes.store", store), \
         patch("web.routes.wallet_routes.normalize_wallet", side_effect=lambda chain, w: w):
        yield store


def test_wallet_settings_are_audited_without_the_api_key(client, wallet_store):
    body = {"networks": ["eth"], "token_mode": "all", "birdeye_api_key": "SECRET-KEY-123"}
    response = client.put("/api/wallets/settings", json=body)
    assert response.status_code == 200, response.text
    details = _details(client, "WALLET_SETTINGS_UPDATED")
    assert details["birdeye_key_changed"] is True
    assert details["networks"] == ["eth"]
    assert "SECRET-KEY-123" not in str(client.audit.call_args_list)
    assert "birdeye_api_key" not in details


def test_wallet_settings_unchanged_key_is_reported_unchanged(client, wallet_store):
    assert client.put("/api/wallets/settings", json={"networks": ["eth"]}).status_code == 200
    assert _details(client, "WALLET_SETTINGS_UPDATED")["birdeye_key_changed"] is False


def test_wallet_track_toggle_untrack_label_telegram_poll_are_audited(client, wallet_store):
    wallet_store.toggle_wallet_tracking.return_value = False
    wallet_store.untrack_wallet_by_address.return_value = True
    wallet_store.set_wallet_label.return_value = True
    wallet_store.untrack_wallet.return_value = True
    wallet_store.set_wallet_telegram.return_value = True
    worker = MagicMock()
    worker.recompute.return_value = {"ok": True}
    with patch.dict("sys.modules", {"wallet_tracker.worker": worker}), patch("wallet_tracker.worker", worker, create=True):
        calls = [
            client.post("/api/wallets/tracked", json={"chain": "eth", "wallet": ADDRESS, "label": "whale"}),
            client.post("/api/wallets/tracked/toggle", json={"chain": "eth", "wallet": ADDRESS}),
            client.delete(f"/api/wallets/tracked?chain=eth&wallet={ADDRESS}"),
            client.patch("/api/wallets/tracked/5", json={"label": "renamed"}),
            client.put("/api/wallets/tracked/5/telegram", json={"enabled": True}),
            client.delete("/api/wallets/tracked/5"),
            client.post("/api/wallets/poll"),
        ]
    assert [c.status_code for c in calls] == [200] * 7, [c.text for c in calls]
    assert _actions(client) == [
        "WALLET_TRACKED", "WALLET_UNTRACKED", "WALLET_UNTRACKED", "WALLET_LABEL_UPDATED",
        "WALLET_TELEGRAM_ALERTS_SET", "WALLET_UNTRACKED", "WALLET_POLL_TRIGGERED"]
    assert _details(client, "WALLET_TELEGRAM_ALERTS_SET") == {"tracked_id": 5, "enabled": True}


def test_failed_wallet_mutations_write_no_audit_entry(client, wallet_store):
    wallet_store.untrack_wallet.return_value = False
    wallet_store.set_wallet_label.return_value = False
    assert client.delete("/api/wallets/tracked/9").status_code == 404
    assert client.patch("/api/wallets/tracked/9", json={"label": "x"}).status_code == 404
    assert _actions(client) == []


def test_screener_control_is_audited_with_the_overrides(client):
    with patch("web.routes.research_routes.set_screener_control") as control:
        response = client.post("/api/research/screener/control", json={"enabled": False, "overrides": {}})
    assert response.status_code == 200, response.text
    control.assert_called_once()
    assert _details(client, "SCREENER_CONTROL_SET") == {"enabled": False, "overrides": {}}


def test_master_data_launches_are_audited(client):
    with patch("web.routes.master_data.threading.Thread"), patch("web.routes.master_data._persist"):
        backfill = client.post("/api/master-data/backfill", json={"symbol": "BTCUSDT", "market": "spot", "timeframe": "1h", "years": 1})
        features = client.post("/api/master-data/build-features", json={"symbol": "BTCUSDT", "market": "spot", "timeframe": "1h"})
    assert (backfill.status_code, features.status_code) == (200, 200), (backfill.text, features.text)
    assert _actions(client) == ["MASTER_DATA_BACKFILL_STARTED", "MASTER_DATA_FEATURES_STARTED"]
    assert _details(client, "MASTER_DATA_BACKFILL_STARTED")["job_id"] == backfill.json()["id"]


def test_promotion_policy_update_is_audited_only_when_saved(client):
    body = {"enabled": True, "min_test_trades": 40}
    with patch("web.routes.backtest.set_strategy_auto_promotion_policy"), \
         patch("web.routes.backtest.get_strategy_auto_promotion_policy", return_value=body):
        assert client.put("/api/backtest/promotion-policy", json=body).status_code == 200
    assert _details(client, "BACKTEST_PROMOTION_POLICY_UPDATED")["min_test_trades"] == 40

    client.audit.reset_mock()
    with patch("web.routes.backtest.set_strategy_auto_promotion_policy", side_effect=RuntimeError("db")):
        assert client.put("/api/backtest/promotion-policy", json=body).status_code == 500
    assert _actions(client) == []


def test_telegram_test_is_audited_without_the_message_text(client):
    with patch("web.routes.telegram_routes.test_telegram_connection", return_value={"success": True, "bot": {"username": "b"}}):
        assert client.post("/api/telegram/test", json={"custom_message": "private text"}).status_code == 200
    assert _details(client, "TELEGRAM_TEST_SENT") == {"custom_message": True, "success": True}
    assert "private text" not in str(client.audit.call_args_list)

    client.audit.reset_mock()
    with patch("web.routes.telegram_routes.test_telegram_connection", return_value={"success": False, "error": "bad token"}):
        assert client.post("/api/telegram/test").status_code == 400
    assert _actions(client) == []


def test_ml_retraining_controls_are_audited(client):
    retrainer = "ml.online_retrainer."
    with patch(retrainer + "register_model_for_retraining", return_value={"status": "ok"}), \
         patch(retrainer + "set_retraining_enabled", return_value=False), \
         patch(retrainer + "set_model_retraining_enabled", return_value={"key": "k"}), \
         patch(retrainer + "unregister_model_for_retraining", return_value=True), \
         patch(retrainer + "get_registered_model", return_value=(True, {"enabled": True})), \
         patch(retrainer + "execute_retraining_cycle"):
        calls = [
            client.post("/api/ml/retraining/register", json={"symbol": "BTCUSDT", "market": "spot", "timeframe": "1h", "strategy_name": "trend_ema_v1"}),
            client.put("/api/ml/retraining/enabled", json={"enabled": False}),
            client.patch("/api/ml/retraining/models/k", json={"enabled": False}),
            client.post("/api/ml/retraining/trigger?force=true"),
            client.post("/api/ml/retraining/models/k/trigger"),
            client.delete("/api/ml/retraining/models/k"),
        ]
    assert [c.status_code for c in calls] == [200] * 6, [c.text for c in calls]
    assert _actions(client) == [
        "ML_RETRAINING_MODEL_REGISTERED", "ML_RETRAINING_SUBSYSTEM_SET", "ML_RETRAINING_MODEL_SET",
        "ML_RETRAINING_TRIGGERED", "ML_RETRAINING_TRIGGERED", "ML_RETRAINING_MODEL_REMOVED"]
    assert _details(client, "ML_RETRAINING_SUBSYSTEM_SET") == {"enabled": False}


def test_unknown_retraining_model_is_not_audited(client):
    with patch("ml.online_retrainer.unregister_model_for_retraining", return_value=False):
        assert client.delete("/api/ml/retraining/models/nope").status_code == 404
    assert _actions(client) == []


def test_audit_without_a_request_is_skipped_not_attributed_to_unknown():
    from web.route_audit import audit
    with patch("web.route_audit.log_audit") as log:
        audit(None, "ANYTHING", {"x": 1})
    log.assert_not_called()


def test_audit_failure_never_breaks_the_control(client):
    with patch("web.routes.research_routes.set_screener_control"), \
         patch("web.route_audit.log_audit", side_effect=RuntimeError("db down")):
        response = client.post("/api/research/screener/control", json={"enabled": True, "overrides": {}})
    assert response.status_code == 200
