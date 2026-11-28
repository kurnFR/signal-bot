"""Non-pure (dynamic) exit parity between backtest/simulate.py and the paper engine.

Regression for: a trade without a ``custom_exit_policy`` was opened by the paper
engine as a legacy position, which arms a +1R trailing stop on bar close (and
then ignores the TP) even when USE_TRAILING_STOP is off. Live paper exits then
diverged from the backtest for every non-pure strategy (e.g. BB_REV_INV).

(a) simulate() must attach the exit settings it actually used (no database).
(b) DB-guarded: a trade produced by simulate(), opened through the real
    _insert_position and driven through the real
    sync_and_evaluate_paper_trading(), must exit exactly as the simulator did.
    Skipped unless MYSQL_DATABASE=signal_bot_test (same guard as
    tests/test_pure_tp_sl.py).
"""
import json
import os
import unittest
from unittest.mock import patch

import pandas as pd

from backtest.simulate import (
    PURE_TP_SL_NO_TIMEOUT,
    PURE_TP_SL_TRAIL_SENTINEL,
    simulate,
)
import paper.engine as pe

BASE_T = 1_700_000_000_000
HOUR = 3_600_000
SIGNAL_T = BASE_T + HOUR          # bar 1 fires the signal, entry on bar 2
ENTRY_T = BASE_T + 2 * HOUR


def _params(**overrides):
    params = {
        "BACKTEST_FEE_PCT": 0.001,
        "BACKTEST_SLIPPAGE_PCT": 0.0005,
        "BACKTEST_MAX_HOLD_BARS": 200,
        "USE_TRAILING_STOP": False,
        "TRAIL_ACTIVATION_R": 1.0,
        "TRAIL_DISTANCE_ATR_MULT": 1.5,
        "market": "spot",
        "symbol": "BTCUSDT",
    }
    params.update(overrides)
    return params


def _long_once(row, prev_row, params):
    return int(row["open_time"]) == SIGNAL_T


def _never_short(row, prev_row, params):
    return False


def _stop_target(direction, entry_price, atr, row, params):
    # Entry ~100 -> SL 98 (1R = 2), TP 104 (2R).
    if direction == "LONG":
        return entry_price - 2.0, entry_price + 4.0
    return entry_price + 2.0, entry_price - 4.0


def _frame(specs, pad_bars=60, pad_price=100.0):
    """specs: (open, high, low, close) for bars 0..n-1; padded flat afterwards."""
    rows = list(specs)
    rows += [(pad_price, pad_price + 0.5, pad_price - 0.5, pad_price)] * pad_bars
    return pd.DataFrame([
        {"open_time": BASE_T + i * HOUR, "open": o, "high": h, "low": lo,
         "close": c, "volume": 10.0, "atr": 1.0}
        for i, (o, h, lo, c) in enumerate(rows)
    ])


# +1.5R close on bar 3, then bar 4 hits TP (104). No trailing in the simulator.
def _tp_after_plus_1r_close():
    return _frame([
        (100, 101, 99, 100),
        (100, 101, 99, 100),
        (100, 101, 99, 100),          # entry bar
        (101, 103.0, 100.5, 103.0),   # closes +1.5R, high below TP
        (103, 104.5, 102.8, 104.0),   # TP touched
    ], pad_price=104.0)


# +1.5R close on bar 3, then bar 4 reverses through the original SL (98).
def _sl_after_plus_1r_close():
    return _frame([
        (100, 101, 99, 100),
        (100, 101, 99, 100),
        (100, 101, 99, 100),
        (101, 103.5, 100.5, 103.0),
        (102, 102.5, 96, 97),
    ], pad_price=97.0)


def _flat_300():
    return _frame([(100, 100.5, 99.5, 100)] * 3, pad_bars=297)


def _simulate_one(df, **param_overrides):
    trades = simulate(df, _params(**param_overrides), _long_once, _never_short, _stop_target)
    assert len(trades) == 1, f"expected exactly one simulated trade, got {len(trades)}"
    return trades[0]


class TestSimulateAttachesNonPurePolicy(unittest.TestCase):
    def test_trailing_off_attaches_disabled_policy_with_timeout(self):
        t = _simulate_one(_sl_after_plus_1r_close(), USE_TRAILING_STOP=False)
        self.assertEqual(t["custom_exit_policy"], {
            "enabled": False, "activation_r": 1.0, "distance_atr": 1.5,
            "max_hold_bars": 200, "entry_open": t["raw_entry_price"],
            "atr": t["atr_at_signal"],
        })

    def test_trailing_on_attaches_enabled_policy_with_configured_values(self):
        t = _simulate_one(
            _sl_after_plus_1r_close(), USE_TRAILING_STOP=True,
            TRAIL_ACTIVATION_R=1.25, TRAIL_DISTANCE_ATR_MULT=2.0,
            BACKTEST_MAX_HOLD_BARS=120,
        )
        policy = t["custom_exit_policy"]
        self.assertTrue(policy["enabled"])
        self.assertEqual(policy["activation_r"], 1.25)
        self.assertEqual(policy["distance_atr"], 2.0)
        self.assertEqual(policy["max_hold_bars"], 120)

    def test_pure_mode_policy_is_unchanged(self):
        t = _simulate_one(_sl_after_plus_1r_close(), PURE_TP_SL=True, USE_TRAILING_STOP=True)
        policy = t["custom_exit_policy"]
        self.assertFalse(policy["enabled"])
        self.assertEqual(policy["activation_r"], PURE_TP_SL_TRAIL_SENTINEL)
        self.assertEqual(policy["max_hold_bars"], PURE_TP_SL_NO_TIMEOUT)

    def test_simulator_exits_are_not_changed_by_attaching_the_policy(self):
        self.assertEqual(_simulate_one(_sl_after_plus_1r_close())["exit_reason"], "SL")
        self.assertEqual(_simulate_one(_tp_after_plus_1r_close())["exit_reason"], "TP")
        self.assertEqual(_simulate_one(_flat_300())["exit_reason"], "TIMEOUT")


class TestNonPureEngineParityDB(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        if os.getenv("MYSQL_DATABASE") != "signal_bot_test":
            raise unittest.SkipTest("Set MYSQL_DATABASE=signal_bot_test to run against an isolated test database.")
        import db.db as db
        from mysql.connector import Error as DatabaseError
        settings = patch.dict(db.MYSQL_CONFIG, host="127.0.0.1",
                              port=int(os.getenv("MYSQL_PORT", "3306")),
                              database="signal_bot_test")
        settings.start()
        cls.addClassCleanup(settings.stop)
        pool_override = patch.object(db, "_pool", None)
        pool_override.start()
        cls.addClassCleanup(pool_override.stop)
        try:
            cls.pool = db.get_pool()
            conn = cls.pool.get_connection()
        except DatabaseError as e:
            if e.errno not in {2002, 2003}:
                raise
            raise unittest.SkipTest(f"Isolated test database unavailable: {e}")
        try:
            cur = conn.cursor()
            cur.execute("SELECT DATABASE()")
            if cur.fetchone()[0] != "signal_bot_test":
                raise AssertionError("Database isolation guard failed")
            cur.close()
        finally:
            conn.close()

    def setUp(self):
        conn = self.pool.get_connection()
        try:
            cur = conn.cursor()
            for table in ("paper_trades", "paper_orders", "paper_positions",
                          "paper_configs", "funding_rate"):
                cur.execute(f"DELETE FROM {table}")
            conn.commit()
            cur.close()
        finally:
            conn.close()

    @staticmethod
    def _engine_df(sim_df):
        rows = []
        for _, b in sim_df.iterrows():
            rows.append({
                "open_time": float(b["open_time"]), "open": float(b["open"]),
                "high": float(b["high"]), "low": float(b["low"]),
                "close": float(b["close"]), "volume": 100.0, "is_closed": 1,
                "rsi": 50.0, "macd": 0.0, "macd_signal": 0.0, "macd_hist": 0.0,
                "atr": float(b["atr"]), "atr_pct": 1.0,
                "volume_sma": 100.0, "volume_ratio": 1.0, "support": 45000.0,
                "resistance": 55000.0, "swing_high": 55000.0, "swing_low": 45000.0,
                "fib_0": 45000.0, "fib_236": 47000.0, "fib_382": 49000.0,
                "fib_5": 50000.0, "fib_618": 51000.0, "fib_786": 53000.0,
                "fib_1": 55000.0,
            })
        return pd.DataFrame(rows)

    def _run_engine_like_paper(self, sim_df, sim_trade):
        """Open the simulator's trade as a real non-pure paper position and
        replay the same bars through the real Phase-1 exit loop."""
        conn = self.pool.get_connection()
        try:
            cur = conn.cursor()
            cur.execute(
                """INSERT INTO paper_configs (symbol, market, timeframe, strategy_name,
                       is_active, allocated_capital, risk_per_trade_pct, strategy_params)
                   VALUES ('BTCUSDT', 'spot', '1h', 'trend_ema_v1', 1, 5000.0, 1.0, %s)""",
                (json.dumps({}),))
            conn.commit()
            cfg_id = cur.lastrowid
            cur.close()
        finally:
            conn.close()
        cfg = next(c for c in pe.get_paper_configs() if c["id"] == cfg_id)
        self.assertNotIn("PURE_TP_SL", cfg["strategy_params"] or {})

        trade = {
            "direction": sim_trade["direction"],
            "entry_price": sim_trade["entry_price"],
            "stop_loss": sim_trade["stop_loss"],
            "take_profit": sim_trade["take_profit"],
            "atr_at_signal": sim_trade["atr_at_signal"],
        }
        if "custom_exit_policy" in sim_trade:
            trade["custom_exit_policy"] = sim_trade["custom_exit_policy"]
        with patch("paper.circuit_breaker.check_exposure_limit", return_value=(True, "")):
            pos_id = pe._insert_position(cfg, trade, sim_trade["raw_entry_price"], ENTRY_T)
        self.assertIsNotNone(pos_id)

        with patch("paper.engine.fetch_ohlcv_with_features_df", return_value=self._engine_df(sim_df)), \
             patch("paper.engine.STRATEGIES", {"trend_ema_v1": lambda df, p: []}):
            pe.sync_and_evaluate_paper_trading()
        return pe.get_paper_trades()

    def _assert_engine_matches_simulator(self, sim_df, expected_reason, **param_overrides):
        sim_trade = _simulate_one(sim_df, **param_overrides)
        self.assertEqual(sim_trade["exit_reason"], expected_reason, "simulator premise changed")
        trades = self._run_engine_like_paper(sim_df, sim_trade)
        self.assertEqual(
            len(trades), 1,
            f"paper engine did not close the position; simulator exited {expected_reason}",
        )
        self.assertEqual(trades[0]["exit_reason"], sim_trade["exit_reason"])

    def test_sl_after_plus_1r_close_is_sl_not_trail(self):
        # Pre-fix: engine armed trailing at the +1.5R close and exited TRAIL.
        self._assert_engine_matches_simulator(_sl_after_plus_1r_close(), "SL", USE_TRAILING_STOP=False)

    def test_tp_after_plus_1r_close_still_hits_tp(self):
        # Pre-fix: trailing armed at +1.5R and the TP was never checked again.
        self._assert_engine_matches_simulator(_tp_after_plus_1r_close(), "TP", USE_TRAILING_STOP=False)

    def test_timeout_matches_simulator(self):
        self._assert_engine_matches_simulator(_flat_300(), "TIMEOUT", USE_TRAILING_STOP=False)

    def test_trailing_enabled_matches_simulator(self):
        self._assert_engine_matches_simulator(_sl_after_plus_1r_close(), "TRAIL", USE_TRAILING_STOP=True)


if __name__ == "__main__":
    unittest.main()
