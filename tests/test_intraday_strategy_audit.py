import os

import numpy as np
import pandas as pd
import pytest

from backtest.accounting import calculate_position_size, calculate_trade_accounting
from backtest.intraday_audit import END, START, INTERVALS, portfolio, validate_data
from backtest.params import BASE_PARAMS
from backtest.strategies import double_pattern, pairs_ratio, supply_demand
from features.indicators import atr, rsi


def test_wilder_seed_and_recursive_updates():
    frame = pd.DataFrame({"close": [100, 102, 101, 104, 102], "high": [101, 104, 103, 107, 105],
                          "low": [99, 100, 100, 103, 100]}, index=[10, 20, 30, 40, 50])
    result = rsi(frame, 3)
    assert result.iloc[:3].isna().all()
    assert result.iloc[3] == pytest.approx(100 * 5 / 6)
    assert result.iloc[4] == pytest.approx(100 * 10 / 18)
    assert atr(frame, 3).atr.iloc[2:4].tolist() == pytest.approx([3, 4])
    for closes, expected in [([1, 2, 3, 4], 100), ([4, 3, 2, 1], 0), ([1, 1, 1, 1], 50)]:
        assert rsi(pd.DataFrame({"close": closes}), 3).iloc[-1] == pytest.approx(expected)


@pytest.mark.parametrize("direction, stop, sign", [("LONG", 95, 1), ("SHORT", 105, -1)])
def test_trade_r_reconciles_to_paper_fill_and_risk_budget(direction, stop, sign):
    entry_fill = 100 * (1 + sign * 0.001)
    exit_fill = 110 * (1 - sign * 0.001)
    size = calculate_position_size(10_000, 0.5, entry_fill, stop)
    trade = calculate_trade_accounting(direction, size.quantity, 100, 110, 0.002,
                                       entry_slippage_pct=0.001, stop_price=stop, funding_cost=sign * 1.5)
    expected = size.quantity * (sign * (exit_fill - entry_fill) - 0.002 * (entry_fill + exit_fill)) - sign * 1.5
    assert trade["risk_amount"] == pytest.approx(50)
    assert trade["net_pnl"] == pytest.approx(expected)
    assert trade["r_multiple"] == pytest.approx(expected / 50)


@pytest.mark.parametrize("rule,key,below,above", [
    (double_pattern._long_condition, "double_bottom_neckline", 99, 101),
    (double_pattern._short_condition, "double_top_neckline", 101, 99),
])
def test_first_and_replaced_necklines_require_cross_of_current_level(rule, key, below, above):
    params = {"VOLATILITY_THRESHOLD_PCT": 0.3}
    row = pd.Series({key: 100, "atr_pct": 1, "close": above})
    assert rule(row, pd.Series({key: np.nan, "close": below}), params)
    assert not rule(row, pd.Series({key: above * 2, "close": above}), params)


@pytest.mark.parametrize("direction", [1, -1])
def test_zone_is_visible_only_from_retest_until_max_age(direction):
    opens = np.array([100., 100., 103., 104.])
    closes = np.array([100., 103., 104., 104.])
    if direction == -1:
        opens, closes = 200 - opens, 200 - closes
    bars = pd.DataFrame({"open": opens, "close": closes, "high": np.maximum(opens, closes) + 1,
                         "low": np.minimum(opens, closes) - 1, "atr": 1.})
    zones = supply_demand._precompute_zones(bars, {"SD_MAX_ZONE_AGE_BARS": 1,
                                           "SD_BASE_MAX_ATR_MULT": 0.3, "SD_DISPLACEMENT_ATR_MULT": 2})
    column = "active_demand_low" if direction == 1 else "active_supply_high"
    assert zones[column].notna().tolist() == [False, False, True, False]


def test_audit_rejects_missing_intraday_bars_and_settlements():
    step = INTERVALS["1h"]
    times = np.arange(START, END, step)
    bars = pd.DataFrame({"open_time": times, "close_time": times + step - 1, "open": 2,
                         "high": 3, "low": 1, "close": 2, "volume": 4})
    validate_data(bars, "BTCUSDT", "1h")
    with pytest.raises(ValueError, match="candles"):
        validate_data(bars.drop(index=80), "BTCUSDT", "1h")
    events = pd.DataFrame({"event_time": np.arange(START - 24 * step, END, 8 * step),
                           "mark_price": 2, "funding_rate": 0})
    validate_data(events, "BTCUSDT", "funding")
    with pytest.raises(ValueError, match="funding"):
        validate_data(events.drop(index=40), "BTCUSDT", "funding")


def test_research_account_caps_notional_and_compounds_net_results():
    trades = [
        {"entry_price": 100., "stop_loss": 99.9, "net_pnl": 0.5, "r_multiple": 5.},
        {"entry_price": 100., "stop_loss": 95., "net_pnl": -6., "r_multiple": -1.2},
    ]
    result = portfolio(trades)
    assert result["wins"] == 1
    assert result["pnl_usdt"] == pytest.approx(50. - 60.3)
    assert result["pf"] == pytest.approx(50. / 60.3)
    assert result["max_dd_pct"] == pytest.approx(0.6)
    assert portfolio(trades[:1])["pf"] == float("inf")
    assert portfolio([])["pf"] is None


@pytest.mark.parametrize("runner", [pairs_ratio.run, pairs_ratio.run_inverse])
def test_ratio_runners_identify_synthetic_trades_without_caller_metadata(runner):
    times = START + np.arange(80) * INTERVALS["1h"]
    close = 100. + 3 * np.sin(np.arange(80) / 2)
    bars = pd.DataFrame({"open_time": times, "open": close, "close": close, "high": close + 1, "low": close - 1})
    base = bars.assign(open=100., close=100., high=101., low=99.)
    params = dict(BASE_PARAMS, market="futures", symbol="TEST", timeframe="1h", pair_df=base,
                  PAIRS_ZSCORE_LOOKBACK_BARS=5, PAIRS_ZSCORE_ENTRY_THRESHOLD=0.6, BACKTEST_MAX_HOLD_BARS=2,
                  funding_events=[(times[20], 100., 0.001)])
    trades = runner(bars, params)
    assert trades
    assert all(t["funding_status"] == "unsupported_pairs_ratio_two_leg" for t in trades)


@pytest.mark.skipif(os.getenv("MYSQL_DATABASE") != "signal_bot_test", reason="requires isolated MariaDB")
def test_funding_snapshot_cannot_be_settled_or_replace_a_settlement():
    from uuid import uuid4
    from db.db import fetch_settled_funding_events, get_latest_funding_time, get_pool, upsert_funding

    pool = get_pool()
    symbol = "T" + uuid4().hex[:16]
    quote = (symbol, 1, "100", "100", "0.12", 8)
    settled = (symbol, 1, "99", None, "-0.01", None)
    later_quote = (symbol, 2, "100", "100", "0.12", 8)
    with pool.get_connection() as conn, conn.cursor() as cur:
        cur.execute("SELECT DATABASE()")
        assert cur.fetchone()[0] == "signal_bot_test"
        try:
            upsert_funding([quote], pool=pool, snapshot=True)
            assert get_latest_funding_time(symbol, pool=pool) is None
            upsert_funding([settled], pool=pool)
            upsert_funding([quote, later_quote], pool=pool, snapshot=True)
            assert fetch_settled_funding_events(symbol, 0, 8, pool=pool) == [(1, 99., -0.01)]
            assert get_latest_funding_time(symbol, pool=pool) == 1
        finally:
            cur.execute("DELETE FROM funding_rate WHERE symbol=%s", (symbol,))
            conn.commit()
