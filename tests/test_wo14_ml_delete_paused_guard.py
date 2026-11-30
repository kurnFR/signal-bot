"""Tests for WO-14: paused unarchived deployments must block ML model/experiment deletion."""
import json
import os
import uuid
from unittest.mock import MagicMock, patch

import pytest
from fastapi.testclient import TestClient

from web.app import app
from web.routes import ml_routes


def _admin():
    return {
        "id": 1,
        "username": "admin01",
        "email": None,
        "role": "admin",
        "is_active": 1,
        "must_change_password": 0,
    }


def test_active_paper_deployments_query_includes_paused_unarchived_deployments():
    conn = MagicMock()
    cur = MagicMock()
    cur.fetchall.return_value = [(14,)]
    conn.cursor.return_value = cur
    pool = MagicMock()
    pool.get_connection.return_value = conn

    with patch("web.routes.ml_routes.get_pool", return_value=pool):
        ids = ml_routes._active_paper_deployments_for_models(["model-paused"])

    assert ids == [14]
    sql = cur.execute.call_args.args[0]
    assert "archived_at IS NULL" in sql
    assert "is_active = 1" not in sql


def test_paused_unarchived_deployment_blocks_delete_until_archived_mariadb(tmp_path):
    if os.getenv("WALLET_TRACKER_MARIADB_TESTS") != "1":
        pytest.skip("opt-in MariaDB integration test")

    from db.db import get_pool

    tag = uuid.uuid4().hex[:10]
    model_id = f"wo14-model-{tag}"
    exp_id = f"wo14-exp-{tag}"
    models_dir = tmp_path / "ml_models"
    results_dir = tmp_path / "ml_results"
    models_dir.mkdir()
    results_dir.mkdir()
    (models_dir / f"{model_id}.json").write_text(
        json.dumps({"model_id": model_id, "experiment_id": exp_id}),
        encoding="utf-8",
    )
    (models_dir / f"{model_id}.joblib").write_bytes(b"weights")
    (results_dir / f"{exp_id}.json").write_text(
        json.dumps({"experiment_id": exp_id}),
        encoding="utf-8",
    )

    conn = get_pool().get_connection()
    cur = conn.cursor()
    created_id = None
    try:
        # Paused (is_active=0) but unarchived (archived_at=NULL) deployment.
        cur.execute(
            """
            INSERT INTO paper_configs
                (symbol, market, timeframe, strategy_name, is_active, archived_at, ml_model_id)
            VALUES (%s, 'spot', '1h', 'trend_ema_v1', 0, NULL, %s)
            """,
            (f"W14{tag[:6]}USDT", model_id),
        )
        created_id = cur.lastrowid
        conn.commit()

        client = TestClient(app, raise_server_exceptions=False)
        with patch("web.app.authenticate_request", return_value=_admin()), \
             patch("web.auth.authenticate_request", return_value=_admin()), \
             patch("web.routes.ml_routes.ML_MODELS_DIR", models_dir), \
             patch("web.routes.ml_routes.ML_RESULTS_DIR", results_dir):
            model_conflict = client.delete(f"/api/ml/models/{model_id}")
            exp_conflict = client.delete(f"/api/ml/experiments/{exp_id}")
            assert model_conflict.status_code == 409
            assert str(created_id) in model_conflict.json()["detail"]
            assert exp_conflict.status_code == 409
            assert str(created_id) in exp_conflict.json()["detail"]

            # Archiving the deployment releases the model and experiment for deletion.
            cur.execute("UPDATE paper_configs SET archived_at = UTC_TIMESTAMP() WHERE id = %s", (created_id,))
            conn.commit()

            assert client.delete(f"/api/ml/models/{model_id}").status_code == 200
            assert client.delete(f"/api/ml/experiments/{exp_id}").status_code == 200
    finally:
        if created_id is not None:
            cur.execute("DELETE FROM paper_configs WHERE id = %s", (created_id,))
        cur.execute("DELETE FROM audit_logs WHERE details LIKE %s", (f"%{tag}%",))
        conn.commit()
        cur.close()
        conn.close()
