"""Paper route hardening: deploy must not wipe overrides, explicit timeframe for
RetailBot2-family strategies, opt-in PATCH merge, audit trail, breaker-reset role."""
import unittest
from unittest.mock import patch

from fastapi.testclient import TestClient

from paper.engine import _UNSET
from web.app import app


def _user(role="trader"):
    return {"id": 42, "username": "test-user", "email": None, "role": role,
            "is_active": 1, "must_change_password": 0}


def _actions(audit):
    return [c.args[0] for c in audit.call_args_list]


class TestPaperRoutesHardening(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.client = TestClient(app, raise_server_exceptions=False)

    # -- /deploy must not wipe stored overrides ------------------------------
    def _deploy(self, payload, role="trader"):
        with patch("web.app.authenticate_request", return_value=_user(role)), \
             patch("web.routes.paper_routes.set_paper_config", return_value={"id": 9, "status": "success"}) as save, \
             patch("web.routes.paper_routes.sync_and_evaluate_paper_trading", return_value={}), \
             patch("web.routes.paper_routes.log_audit") as audit:
            response = self.client.post("/api/paper/deploy", json=payload)
        return response, save, audit

    def test_deploy_without_params_preserves_stored_overrides(self):
        response, save, _ = self._deploy({"symbol": "BTCUSDT", "market": "spot", "timeframe": "15m",
                                          "strategy_name": "BB_REV_INV"})
        self.assertEqual(response.status_code, 200)
        self.assertIs(save.call_args.kwargs["strategy_params"], _UNSET)

    def test_deploy_with_params_sets_them(self):
        response, save, _ = self._deploy({"symbol": "BTCUSDT", "market": "spot", "timeframe": "15m",
                                          "strategy_name": "BB_REV_INV", "params": {"PURE_TP_SL": True}})
        self.assertEqual(response.status_code, 200)
        self.assertEqual(save.call_args.kwargs["strategy_params"], {"PURE_TP_SL": True})

    def test_deploy_is_audited(self):
        response, _, audit = self._deploy({"symbol": "BTCUSDT", "market": "spot", "timeframe": "15m",
                                           "strategy_name": "BB_REV_INV"})
        self.assertEqual(response.status_code, 200)
        self.assertIn("PAPER_STRATEGY_DEPLOYED", _actions(audit))
        details = next(c.args[3] for c in audit.call_args_list if c.args[0] == "PAPER_STRATEGY_DEPLOYED")
        self.assertEqual((details["strategy_name"], details["timeframe"], details["config_id"]),
                         ("BB_REV_INV", "15m", 9))

    # -- explicit timeframe for the RetailBot2 family ------------------------
    def test_retailbot2_family_requires_explicit_timeframe_on_deploy(self):
        response, save, _ = self._deploy({"symbol": "BTCUSDT", "market": "spot", "strategy_name": "BB_REV_INV"})
        self.assertEqual(response.status_code, 400)
        self.assertIn("timeframe is required", response.json()["detail"])
        save.assert_not_called()

    def test_other_strategies_keep_the_default_timeframe(self):
        response, save, _ = self._deploy({"symbol": "BTCUSDT", "market": "spot", "strategy_name": "trend_ema_v1"})
        self.assertEqual(response.status_code, 200)
        self.assertEqual(save.call_args.args[2], "1d")

    def test_retailbot2_family_requires_explicit_timeframe_on_configs(self):
        body = {"symbol": "BTCUSDT", "market": "spot", "strategy_name": "BB_REV_INV", "is_active": True}
        with patch("web.app.authenticate_request", return_value=_user()), \
             patch("web.routes.paper_routes.set_paper_config", return_value={"id": 1}) as save, \
             patch("web.routes.paper_routes.log_audit"):
            missing = self.client.post("/api/paper/configs", json=body)
            given = self.client.post("/api/paper/configs", json={**body, "timeframe": "15m"})
        self.assertEqual(missing.status_code, 400)
        self.assertEqual(given.status_code, 200)
        self.assertEqual(save.call_count, 1)

    # -- PATCH params: replace by default, merge only on request -------------
    def _patch(self, body, stored=None, configs=True):
        rows = [{"id": 15, "strategy_name": "BB_REV_INV", "strategy_params": stored}] if configs else []
        with patch("web.app.authenticate_request", return_value=_user()), \
             patch("web.routes.paper_routes.get_paper_configs", return_value=rows), \
             patch("web.routes.paper_routes.update_paper_deployment", return_value=True) as update, \
             patch("web.routes.paper_routes.log_audit") as audit:
            response = self.client.patch("/api/paper/configs/15", json=body)
        return response, update, audit

    def test_patch_params_replaces_by_default(self):
        response, update, _ = self._patch({"params": {"PURE_TP_SL": True}},
                                          stored={"PURE_TP_SL": False, "ATR_SL_MULTIPLIER": 2.0})
        self.assertEqual(response.status_code, 200)
        update.assert_called_once_with(15, strategy_params={"PURE_TP_SL": True})

    def test_patch_params_merge_adds_updates_and_removes_keys(self):
        response, update, _ = self._patch(
            {"params": {"PURE_TP_SL": True, "ATR_SL_MULTIPLIER": None}, "merge_params": True},
            stored={"ATR_SL_MULTIPLIER": 2.0, "RB2_RISK_REWARD_RATIO": 3.0})
        self.assertEqual(response.status_code, 200)
        update.assert_called_once_with(15, strategy_params={"RB2_RISK_REWARD_RATIO": 3.0, "PURE_TP_SL": True})

    def test_patch_params_merge_that_removes_everything_clears_overrides(self):
        response, update, _ = self._patch({"params": {"PURE_TP_SL": None}, "merge_params": True},
                                          stored={"PURE_TP_SL": True})
        self.assertEqual(response.status_code, 200)
        update.assert_called_once_with(15, strategy_params=None)

    def test_patch_params_merge_unknown_deployment_is_404(self):
        response, update, _ = self._patch({"params": {"PURE_TP_SL": True}, "merge_params": True}, configs=False)
        self.assertEqual(response.status_code, 404)
        update.assert_not_called()

    def test_patch_is_audited_with_changed_fields(self):
        response, _, audit = self._patch({"is_active": False, "telegram_enabled": False})
        self.assertEqual(response.status_code, 200)
        details = next(c.args[3] for c in audit.call_args_list if c.args[0] == "PAPER_CONFIG_UPDATED")
        self.assertEqual(details["config_id"], 15)
        self.assertEqual(details["fields"], ["is_active", "telegram_enabled"])
        self.assertIs(details["is_active"], False)

    # -- audit trail for the remaining controls ------------------------------
    def test_controls_are_audited(self):
        cases = [
            ("delete", "/api/paper/configs/15", "PAPER_CONFIG_ARCHIVED", "delete_paper_config", True),
            ("post", "/api/paper/positions/7/close", "PAPER_POSITION_CLOSED_MANUAL", "manual_close_position",
             {"status": "success"}),
            ("post", "/api/paper/orders/7/cancel", "PAPER_ORDER_CANCELLED", "cancel_pending_order", True),
            ("post", "/api/paper/configs/batch", "PAPER_CONFIG_BATCH", "batch_update_paper_configs", 2),
        ]
        for method, url, action, target, rv in cases:
            with self.subTest(action=action), \
                 patch("web.app.authenticate_request", return_value=_user("admin")), \
                 patch(f"web.routes.paper_routes.{target}", return_value=rv), \
                 patch("web.routes.paper_routes.log_audit") as audit:
                kwargs = {"json": {"strategy_name": "BB_REV_INV", "action": "pause_all"}} if "batch" in url else {}
                response = getattr(self.client, method)(url, **kwargs)
                self.assertEqual(response.status_code, 200, response.text)
                self.assertIn(action, _actions(audit))

    def test_emergency_stop_and_reset_are_audited(self):
        with patch("web.app.authenticate_request", return_value=_user("admin")), \
             patch("paper.circuit_breaker.trip_emergency_stop"), \
             patch("paper.circuit_breaker.reset_emergency_stop"), \
             patch("paper.circuit_breaker.get_circuit_breaker_status", return_value={}), \
             patch("web.routes.paper_routes.log_audit") as audit:
            self.assertEqual(self.client.post("/api/paper/circuit-breakers/emergency-stop").status_code, 200)
            self.assertEqual(self.client.post("/api/paper/circuit-breakers/reset").status_code, 200)
        self.assertEqual(_actions(audit), ["PAPER_EMERGENCY_STOP", "PAPER_BREAKER_RESET"])

    def test_audit_failure_never_blocks_a_control(self):
        with patch("web.app.authenticate_request", return_value=_user("admin")), \
             patch("web.routes.paper_routes.delete_paper_config", return_value=True), \
             patch("web.routes.paper_routes.log_audit", side_effect=RuntimeError("db down")):
            response = self.client.delete("/api/paper/configs/15")
        self.assertEqual(response.status_code, 200)

    # -- breaker reset is admin-only; the stop stays available to traders ----
    def test_breaker_reset_is_admin_only_but_trader_can_trip_the_stop(self):
        with patch("paper.circuit_breaker.trip_emergency_stop"), \
             patch("paper.circuit_breaker.reset_emergency_stop") as reset, \
             patch("paper.circuit_breaker.get_circuit_breaker_status", return_value={}), \
             patch("web.routes.paper_routes.log_audit"):
            for role, trip, rst in (("viewer", 403, 403), ("trader", 200, 403), ("admin", 200, 200)):
                with self.subTest(role=role), patch("web.app.authenticate_request", return_value=_user(role)):
                    self.assertEqual(self.client.post("/api/paper/circuit-breakers/emergency-stop").status_code, trip)
                    self.assertEqual(self.client.post("/api/paper/circuit-breakers/reset").status_code, rst)
        self.assertEqual(reset.call_count, 1)


if __name__ == "__main__":
    unittest.main()
