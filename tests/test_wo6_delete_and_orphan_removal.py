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


def test_ml_delete_routes_are_admin_only_in_role_matrix():
    from web.app import _role_allowed

    for path in ("/api/ml/models/model-1", "/api/ml/experiments/exp-1"):
        assert _role_allowed("DELETE", path, "admin") is True
        assert _role_allowed("DELETE", path, "trader") is False
        assert _role_allowed("DELETE", path, "viewer") is False
        # Read access stays open to authenticated roles.
        for role in ("admin", "trader", "viewer"):
            assert _role_allowed("GET", path, role) is True

    # Middleware blocks trader before reaching route dependency.
    client = _client()
    with patch("web.app.authenticate_request", return_value=_user("trader")):
        assert client.delete("/api/ml/models/model-1").status_code == 403
        assert client.delete("/api/ml/experiments/exp-1").status_code == 403


def test_delete_ml_paths_reject_traversal_symlinks_and_reserved_files(tmp_path):
    import os
    import pytest

    models_dir = tmp_path / "ml_models"
    results_dir = tmp_path / "ml_results"
    outside_dir = tmp_path / "outside"
    models_dir.mkdir()
    results_dir.mkdir()
    outside_dir.mkdir()

    outside_json = outside_dir / "secret.json"
    outside_json.write_text('{"secret": true}', encoding="utf-8")
    real_model = models_dir / "real-model.json"
    real_model.write_text(json.dumps({"model_id": "real-model"}), encoding="utf-8")
    real_weights = models_dir / "real-model.joblib"
    real_weights.write_bytes(b"weights")
    registry_file = models_dir / "retraining_registry.json"
    registry_file.write_text('{"entries": []}', encoding="utf-8")
    state_file = models_dir / "retraining_state.json"
    state_file.write_text('{"state": "ok"}', encoding="utf-8")

    real_exp = results_dir / "real-exp.json"
    real_exp.write_text(json.dumps({"experiment_id": "real-exp"}), encoding="utf-8")

    if hasattr(os, "symlink"):
        (models_dir / "escape-model.json").symlink_to(outside_json)
        (models_dir / "intra-model.json").symlink_to(real_model)
        (models_dir / "weights-escape.json").write_text(json.dumps({"model_id": "weights-escape"}), encoding="utf-8")
        (models_dir / "weights-escape.joblib").symlink_to(outside_json)
        (results_dir / "escape-exp.json").symlink_to(outside_json)
        (results_dir / "intra-exp.json").symlink_to(real_exp)

    client = _client()
    with patch("web.app.authenticate_request", return_value=_user("admin")), \
         patch("web.auth.authenticate_request", return_value=_user("admin")), \
         patch("web.routes.ml_routes.ML_MODELS_DIR", models_dir), \
         patch("web.routes.ml_routes.ML_RESULTS_DIR", results_dir), \
         patch("web.routes.ml_routes._active_paper_deployments_for_models", return_value=[]):

        for bad_id in ("a..b", ".hidden", "%2e%2e%2foutside%2fsecret", "%2fetc%2fpasswd", "foo%5cbar", "real-model%0A"):
            assert client.delete(f"/api/ml/models/{bad_id}").status_code in (404, 422)
            assert client.delete(f"/api/ml/experiments/{bad_id}").status_code in (404, 422)

        assert client.delete("/api/ml/models/missing-model").status_code == 404
        assert client.delete("/api/ml/experiments/missing-exp").status_code == 404

        assert client.delete("/api/ml/models/retraining_registry").status_code == 404
        assert client.delete("/api/ml/models/retraining_state").status_code == 404
        assert registry_file.exists()
        assert state_file.exists()

        if hasattr(os, "symlink"):
            assert client.delete("/api/ml/models/escape-model").status_code == 409
            assert client.delete("/api/ml/models/intra-model").status_code == 409
            assert client.delete("/api/ml/models/weights-escape").status_code == 409
            assert client.delete("/api/ml/experiments/escape-exp").status_code == 422
            assert client.delete("/api/ml/experiments/intra-exp").status_code == 422

    assert outside_json.exists()
    assert real_model.exists()
    assert real_weights.exists()
    assert real_exp.exists()


def test_ml_delete_active_deployment_guard_and_audit_against_mariadb(tmp_path):
    import os
    import uuid
    import pytest
    from db.db import get_pool

    if os.getenv("WALLET_TRACKER_MARIADB_TESTS") != "1":
        pytest.skip("opt-in MariaDB integration test")

    tag = uuid.uuid4().hex[:10]
    filter_model_id = f"wo12-filter-{tag}"
    gen_model_id = f"wo12-gen-{tag}"
    exp_id = f"wo12-exp-{tag}"

    models_dir = tmp_path / "ml_models"
    results_dir = tmp_path / "ml_results"
    models_dir.mkdir()
    results_dir.mkdir()
    (models_dir / f"{filter_model_id}.json").write_text(
        json.dumps({"model_id": filter_model_id, "experiment_id": exp_id}),
        encoding="utf-8",
    )
    (models_dir / f"{filter_model_id}.joblib").write_bytes(b"filter")
    (models_dir / f"{gen_model_id}.json").write_text(
        json.dumps({"model_id": gen_model_id, "experiment_id": "other"}),
        encoding="utf-8",
    )
    (results_dir / f"{exp_id}.json").write_text(
        json.dumps({"experiment_id": exp_id}),
        encoding="utf-8",
    )

    conn = get_pool().get_connection()
    cur = conn.cursor()
    created_ids = []
    try:
        cur.execute(
            """
            INSERT INTO paper_configs
                (symbol, market, timeframe, strategy_name, is_active, ml_model_id, ml_generator_model_id)
            VALUES
                (%s, 'spot', '1h', 'trend_ema_v1', 1, %s, NULL),
                (%s, 'spot', '1h', 'ml_signal_generator_v1', 1, NULL, %s)
            """,
            (f"T1{tag[:6]}USDT", filter_model_id, f"T2{tag[:6]}USDT", gen_model_id),
        )
        conn.commit()
        cur.execute(
            "SELECT id FROM paper_configs WHERE ml_model_id = %s OR ml_generator_model_id = %s",
            (filter_model_id, gen_model_id),
        )
        created_ids = [row[0] for row in cur.fetchall()]
        assert len(created_ids) == 2

        client = _client()
        with patch("web.app.authenticate_request", return_value=_user("admin")), \
             patch("web.auth.authenticate_request", return_value=_user("admin")), \
             patch("web.routes.ml_routes.ML_MODELS_DIR", models_dir), \
             patch("web.routes.ml_routes.ML_RESULTS_DIR", results_dir):
            assert client.delete(f"/api/ml/models/{filter_model_id}").status_code == 409
            assert client.delete(f"/api/ml/models/{gen_model_id}").status_code == 409
            assert client.delete(f"/api/ml/experiments/{exp_id}").status_code == 409

            cur.execute(
                "UPDATE paper_configs SET is_active = 0 WHERE id IN (%s, %s)",
                tuple(created_ids),
            )
            conn.commit()

            # WO-14: paused (unarchived) deployments still block deletion.
            assert client.delete(f"/api/ml/models/{filter_model_id}").status_code == 409
            assert client.delete(f"/api/ml/models/{gen_model_id}").status_code == 409
            assert client.delete(f"/api/ml/experiments/{exp_id}").status_code == 409

            cur.execute(
                "UPDATE paper_configs SET archived_at = UTC_TIMESTAMP() WHERE id IN (%s, %s)",
                tuple(created_ids),
            )
            conn.commit()

            assert client.delete(f"/api/ml/models/{filter_model_id}").status_code == 200
            assert client.delete(f"/api/ml/models/{gen_model_id}").status_code == 200
            assert client.delete(f"/api/ml/experiments/{exp_id}").status_code == 200

        cur.execute(
            "SELECT action, details FROM audit_logs WHERE action IN ('ML_MODEL_DELETE', 'ML_EXPERIMENT_DELETE') ORDER BY id DESC LIMIT 10"
        )
        rows = cur.fetchall()
        details_blob = " ".join(str(r[1]) for r in rows)
        assert filter_model_id in details_blob
        assert gen_model_id in details_blob
        assert exp_id in details_blob
    finally:
        if created_ids:
            placeholders = ", ".join(["%s"] * len(created_ids))
            cur.execute(f"DELETE FROM paper_configs WHERE id IN ({placeholders})", tuple(created_ids))
        cur.execute("DELETE FROM audit_logs WHERE details LIKE %s", (f"%{tag}%",))
        conn.commit()
        cur.close()
        conn.close()
