"""Tests for WO-6: orphan ML route removal and admin-only audited delete endpoints."""
import json
from unittest.mock import MagicMock, patch

from fastapi.testclient import TestClient

from web.app import app


def _user(role: str):
    return {
        "id": 1 if role == "admin" else 2,
        "username": f"{role}01",
        "email": None,
        "role": role,
        "is_active": 1,
        "must_change_password": 0,
    }


def _client():
    return TestClient(app, raise_server_exceptions=False)


def test_orphan_ml_routes_are_removed():
    client = _client()
    with patch("web.app.authenticate_request", return_value=_user("admin")), \
         patch("web.auth.authenticate_request", return_value=_user("admin")):
        assert client.post("/api/ml/rl/train", json={}).status_code in (404, 405)
        assert client.get("/api/ml/rl/models").status_code in (404, 405)
        assert client.post("/api/ml/walk-forward", json={}).status_code in (404, 405)


def test_delete_backtest_run_rbac_and_audit():
    client = _client()
    for role in ("trader", "viewer"):
        with patch("web.app.authenticate_request", return_value=_user(role)), \
             patch("web.auth.authenticate_request", return_value=_user(role)):
            assert client.delete("/api/backtest/runs/42").status_code == 403

    conn = MagicMock()
    cur = MagicMock()
    cur.fetchone.return_value = None
    conn.cursor.return_value = cur
    pool = MagicMock()
    pool.get_connection.return_value = conn

    with patch("web.app.authenticate_request", return_value=_user("admin")), \
         patch("web.auth.authenticate_request", return_value=_user("admin")), \
         patch("web.routes.backtest.get_pool", return_value=pool):
        assert client.delete("/api/backtest/runs/999").status_code == 404

    cur.fetchone.return_value = {
        "id": 42,
        "symbol": "BTCUSDT",
        "market": "spot",
        "timeframe": "1h",
        "strategy_name": "trend_ema_v1",
    }
    with patch("web.app.authenticate_request", return_value=_user("admin")), \
         patch("web.auth.authenticate_request", return_value=_user("admin")), \
         patch("web.routes.backtest.get_pool", return_value=pool), \
         patch("web.routes.backtest.log_audit") as audit:
        resp = client.delete("/api/backtest/runs/42")

    assert resp.status_code == 200
    assert resp.json() == {"status": "deleted", "run_id": 42}
    executed_sql = [c.args[0] for c in cur.execute.call_args_list]
    assert any("DELETE FROM backtest_trades WHERE run_id = %s" in s for s in executed_sql)
    assert any("DELETE FROM backtest_runs WHERE id = %s" in s for s in executed_sql)
    conn.commit.assert_called_once()
    audit.assert_called_once()
    assert audit.call_args.args[0] == "BACKTEST_RUN_DELETE"


def test_delete_ml_model_rbac_active_guard_and_audit(tmp_path):
    models_dir = tmp_path / "ml_models"
    models_dir.mkdir()
    manifest = models_dir / "model-1.json"
    weights = models_dir / "model-1.joblib"
    manifest.write_text(json.dumps({"model_id": "model-1", "experiment_id": "exp-1"}), encoding="utf-8")
    weights.write_bytes(b"weights")

    client = _client()
    for role in ("trader", "viewer"):
        with patch("web.app.authenticate_request", return_value=_user(role)), \
             patch("web.auth.authenticate_request", return_value=_user(role)), \
             patch("web.routes.ml_routes.ML_MODELS_DIR", models_dir):
            assert client.delete("/api/ml/models/model-1").status_code == 403

    # Active deployment reference blocks deletion with 409
    with patch("web.app.authenticate_request", return_value=_user("admin")), \
         patch("web.auth.authenticate_request", return_value=_user("admin")), \
         patch("web.routes.ml_routes.ML_MODELS_DIR", models_dir), \
         patch("web.routes.ml_routes._active_paper_deployments_for_models", return_value=[7]):
        conflict = client.delete("/api/ml/models/model-1")
    assert conflict.status_code == 409
    assert manifest.exists()
    assert weights.exists()

    # Unreferenced model deletes manifest + weights and logs audit
    with patch("web.app.authenticate_request", return_value=_user("admin")), \
         patch("web.auth.authenticate_request", return_value=_user("admin")), \
         patch("web.routes.ml_routes.ML_MODELS_DIR", models_dir), \
         patch("web.routes.ml_routes._active_paper_deployments_for_models", return_value=[]), \
         patch("web.routes.ml_routes.log_audit") as audit:
        ok = client.delete("/api/ml/models/model-1")
    assert ok.status_code == 200
    assert ok.json() == {"status": "deleted", "model_id": "model-1", "deleted_weights": True}
    assert not manifest.exists()
    assert not weights.exists()
    audit.assert_called_once()
    assert audit.call_args.args[0] == "ML_MODEL_DELETE"


def test_delete_ml_experiment_rbac_active_guard_and_audit(tmp_path):
    results_dir = tmp_path / "ml_results"
    models_dir = tmp_path / "ml_models"
    results_dir.mkdir()
    models_dir.mkdir()
    exp_file = results_dir / "exp-1.json"
    exp_file.write_text(json.dumps({"experiment_id": "exp-1"}), encoding="utf-8")
    (models_dir / "model-1.json").write_text(
        json.dumps({"model_id": "model-1", "experiment_id": "exp-1"}),
        encoding="utf-8",
    )

    client = _client()
    with patch("web.app.authenticate_request", return_value=_user("trader")), \
         patch("web.auth.authenticate_request", return_value=_user("trader")), \
         patch("web.routes.ml_routes.ML_RESULTS_DIR", results_dir):
        assert client.delete("/api/ml/experiments/exp-1").status_code == 403

    with patch("web.app.authenticate_request", return_value=_user("admin")), \
         patch("web.auth.authenticate_request", return_value=_user("admin")), \
         patch("web.routes.ml_routes.ML_RESULTS_DIR", results_dir), \
         patch("web.routes.ml_routes.ML_MODELS_DIR", models_dir), \
         patch("web.routes.ml_routes._active_paper_deployments_for_models", return_value=[12]) as active_check:
        conflict = client.delete("/api/ml/experiments/exp-1")
    assert conflict.status_code == 409
    active_check.assert_called_once_with(["model-1"])
    assert exp_file.exists()

    with patch("web.app.authenticate_request", return_value=_user("admin")), \
         patch("web.auth.authenticate_request", return_value=_user("admin")), \
         patch("web.routes.ml_routes.ML_RESULTS_DIR", results_dir), \
         patch("web.routes.ml_routes.ML_MODELS_DIR", models_dir), \
         patch("web.routes.ml_routes._active_paper_deployments_for_models", return_value=[]), \
         patch("web.routes.ml_routes.log_audit") as audit:
        ok = client.delete("/api/ml/experiments/exp-1")
    assert ok.status_code == 200
    assert ok.json() == {"status": "deleted", "experiment_id": "exp-1"}
    assert not exp_file.exists()
    audit.assert_called_once()
    assert audit.call_args.args[0] == "ML_EXPERIMENT_DELETE"
