"""Reproduce the XAU/BTC intraday study using public Binance USD-M futures data."""
import argparse
from concurrent.futures import ProcessPoolExecutor
import json
from pathlib import Path
from tempfile import TemporaryDirectory

import numpy as np
import pandas as pd

from backtest.metrics import compute_metrics
from backtest.params import BASE_PARAMS, validate_param_overrides
from backtest.strategies import STRATEGIES, TREND_ALIGNMENT_STRATEGIES
from backtest.strategies.retail_death_trap import RETAILBOT2_STRATEGY_NAMES
from features.build_features import PARAMS
from features.indicators import compute_all_features


def utc_ms(date):
    return pd.Timestamp(date, tz="UTC").value // 1_000_000


SYMBOLS = ("BTCUSDT", "XAUUSDT")
INTERVALS = {"15m": 900_000, "1h": 3_600_000}
DAY = 86_400_000
START = utc_ms("2026-01-06")
FOLDS = tuple(utc_ms(date) for date in
              ("2026-02-01", "2026-04-01", "2026-06-01", "2026-08-01", "2026-10-01"))
END = utc_ms("2026-11-30")  # exclusive, including for the last funding event
FEE = 0.001
SLIP = 0.0005
CAPITAL = 10_000.0
RISK_FRACTION = 0.005


def candles(symbol, interval, start, end):
    from collectors.backfill_klines import fetch_klines
    from config import FUTURES_KLINE_URL, KLINE_FETCH_LIMIT

    step = INTERVALS[interval]
    rows = []
    for left in range(start, end, step * KLINE_FETCH_LIMIT):
        right = min(end, left + step * KLINE_FETCH_LIMIT)
        page = fetch_klines(FUTURES_KLINE_URL, symbol, interval, left, right - 1)
        rows.extend(row[:7] for row in page)
    return pd.DataFrame(rows, columns=["open_time", "open", "high", "low", "close", "volume", "close_time"])


def settlements(symbol, start, end):
    from collectors.backfill_funding import fetch_funding

    cursor = start - DAY
    rows = []
    while cursor < end:
        page = fetch_funding(symbol, cursor, end - 1)
        if not page:
            break
        for event in page:
            if event["symbol"] != symbol or not cursor <= event["fundingTime"] < end:
                raise ValueError(f"Unexpected funding record for {symbol} at {cursor}")
            rows.append((event["fundingTime"], event["markPrice"], event["fundingRate"]))
        cursor = rows[-1][0] + 1
    return pd.DataFrame(rows, columns=["event_time", "mark_price", "funding_rate"])


def validate_data(frame, symbol, kind, start=START, end=END):
    if kind == "funding":
        ts = frame["event_time"].to_numpy()
        hours = 4 if symbol == "XAUUSDT" else 8
        expected = np.arange(start - DAY, end, hours * INTERVALS["1h"])
        if symbol == "XAUUSDT":
            # Both the June archive and the history endpoint omit this slot.
            expected = expected[expected != utc_ms("2026-06-24 04:00")]
        if (len(ts) != len(expected) or (np.abs(ts - expected) > 60_000).any()
                or not np.isfinite(frame.to_numpy(dtype=float)).all() or (frame.mark_price <= 0).any()):
            raise ValueError(f"Missing, revised or invalid {symbol} funding history")
        return
    step = INTERVALS[kind]
    if (not np.array_equal(frame.open_time, np.arange(start, end, step))
            or not (frame.close_time == frame.open_time + step - 1).all()
            or not np.isfinite(frame.to_numpy(dtype=float)).all()
            or (frame.low <= 0).any() or (frame.volume < 0).any()
            or (frame.high < frame[["open", "close"]].max(axis=1)).any()
            or (frame.low > frame[["open", "close"]].min(axis=1)).any()):
        raise ValueError(f"Missing, out-of-order or invalid {kind} candles")


def write_csv(frame, path, **options):
    path.parent.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(dir=path.parent) as directory:
        staged = Path(directory) / path.name
        frame.to_csv(staged, index=False, **options)
        staged.replace(path)


def snapshot(directory, symbol, kind, start=START, end=END):
    path = directory / f"{symbol}-{kind}.csv"
    if path.exists():
        frame = pd.read_csv(path)
    else:
        raw = settlements(symbol, start, end) if kind == "funding" else candles(symbol, kind, start, end)
        frame = raw.apply(pd.to_numeric)
        validate_data(frame, symbol, kind, start, end)
        write_csv(raw, path)
        frame = pd.read_csv(path)
    validate_data(frame, symbol, kind, start, end)
    return frame


def candidates():
    # Each entry is a distinct runnable library key. Change exit distances and
    # the volatility filter as packages, without an unrestricted grid search.
    reward_keys = {
        "confluence_reversal_v1": "RISK_REWARD_RATIO",
        "breakout_continuation_v1": "BREAKOUT_RISK_REWARD_RATIO",
        "trend_ema_v1": "TREND_RISK_REWARD_RATIO",
        "trend_alignment_v1": "TREND_RISK_REWARD_RATIO",
        "fibonacci_retracement_v1": "FIB_RISK_REWARD_RATIO",
        "smc_liquidity_sweep_v1": "SMC_RISK_REWARD_RATIO",
        "supply_demand_v1": "SD_RISK_REWARD_RATIO",
        "double_pattern_v1": "DOUBLE_PATTERN_RISK_REWARD_RATIO",
        "funding_extreme_reversal_v1": "FUNDING_RISK_REWARD_RATIO",
        "confluence_ensemble_v1": "CONFLUENCE_RISK_REWARD_RATIO",
        "volatility_breakout_v1": "VOL_BREAKOUT_RISK_REWARD_RATIO",
    }
    retail = {"BB_REV", "DBL_PAT", "RSI_CTR", "MA_WHIP", "SR_TRAP", "MACD_DIV", "SPIKE_FADE"}
    names = set(reward_keys) | {f"inverse_{key}" for key in reward_keys}
    names.update(retail | {f"{key}_INV" for key in retail})
    for name in sorted(names):
        yield name, {}
        if name in RETAILBOT2_STRATEGY_NAMES:
            yield name, {"ATR_SL_MULTIPLIER": 3.0, "RB2_RISK_REWARD_RATIO": 1.0}
            yield name, {"ATR_SL_MULTIPLIER": 4.0, "RB2_RISK_REWARD_RATIO": 0.75}
        else:
            base = name.removeprefix("inverse_")
            volatility = ({"VOL_BREAKOUT_ATR_EXPANSION_MULT": 1.5} if base == "volatility_breakout_v1"
                          else {"VOLATILITY_THRESHOLD_PCT": 0.5})
            yield name, {reward_keys[base]: 1, **volatility}


def study_inputs(directory, symbol, interval, end, history_start=START, history_end=END):
    bars = snapshot(directory, symbol, interval, history_start, history_end)
    bars = bars.loc[bars.open_time < end].reset_index(drop=True)
    features = compute_all_features(bars, PARAMS)
    funding = snapshot(directory, symbol, "funding", history_start, history_end)
    funding = funding.loc[funding.event_time < end]
    frame = pd.merge_asof(pd.concat([bars, features], axis=1), funding[["event_time", "funding_rate"]],
                          left_on="open_time", right_on="event_time", direction="backward").drop(columns="event_time")
    # Continuous native bars validated above, starting and ending at UTC midnight.
    daily = bars.groupby(bars.open_time // DAY).agg(open_time=("open_time", "first"), close=("close", "last"))
    return frame, daily.reset_index(drop=True), list(funding.itertuples(index=False, name=None))


def portfolio(trades):
    """Compound a 0.5% stop-distance budget, capped at one times equity in notional."""
    equity = peak = CAPITAL
    max_dd = wins = gross_win = gross_loss = 0
    for trade in trades:
        entry = trade["entry_price"]
        quantity = min(equity * RISK_FRACTION / abs(entry - trade["stop_loss"]), equity / entry)
        pnl = quantity * trade["net_pnl"]  # simulator uses one underlying unit
        equity += pnl
        peak = max(peak, equity)
        max_dd = max(max_dd, 100 * (peak - equity) / peak)
        wins += int(pnl > 0)
        gross_win += max(pnl, 0.0)
        gross_loss -= min(pnl, 0.0)
    return {
        "trades": len(trades), "wins": wins,
        "win_pct": 100 * wins / len(trades) if trades else None,
        "pnl_usdt": equity - CAPITAL, "return_pct": 100 * (equity / CAPITAL - 1),
        "pf": gross_win / gross_loss if gross_loss else (float("inf") if gross_win else None),
        "max_dd_pct": max_dd, "expectancy_r": compute_metrics(trades)["expectancy_r"],
    }


def evaluate(inputs, symbol, interval, name, overrides, start, end, cost_mult=1.0):
    frame, daily, events = inputs
    params = dict(BASE_PARAMS, **validate_param_overrides(overrides))
    params.update(symbol=symbol, market="futures", timeframe=interval, strategy_name=name,
                  funding_events=events, BACKTEST_FEE_PCT=cost_mult * FEE, BACKTEST_SLIPPAGE_PCT=cost_mult * SLIP,
                  _simulation_start_open_time=start, _simulation_end_open_time=end - 1)
    if name in TREND_ALIGNMENT_STRATEGIES:
        params["htf_df"] = daily
    trades = STRATEGIES[name](frame, params)
    if any(t["signal_open_time"] < start or t["exit_time"] >= end for t in trades):
        raise RuntimeError("Trade outside its evaluation window")
    return trades


def selection_key(row):
    # If no rule qualifies, still test one development-only diagnostic per market.
    return (row["dev_pass"], row["enough_trades"], row["positive_blocks"],
            np.median(row["block_returns"]), row["return_pct"], row["wins"])


def check_holdout(directory, symbol, interval, winner):
    name, overrides = winner["strategy"], winner["overrides"]
    inputs = study_inputs(directory, symbol, interval, END)
    checks = []
    for stage, multiple in (("holdout", 1.0), ("holdout_stress", 1.5), ("holdout_lower_cost", 0.5)):
        trades = evaluate(inputs, symbol, interval, name, overrides, FOLDS[-1], END, multiple)
        checks.append(dict(symbol=symbol, interval=interval, stage=stage, strategy=name, overrides=overrides,
                           **portfolio(trades)))
    base, stress, _ = checks
    base["qualified"] = (winner["dev_pass"] and base["trades"] >= 30 and base["win_pct"] >= 55
                         and base["pnl_usdt"] > 0 and stress["pnl_usdt"] > 0)
    return checks


def study_market(task):
    directory, symbol, interval = task
    inputs = study_inputs(directory, symbol, interval, FOLDS[-1])
    rows = []
    for name, overrides in candidates():
        trades = evaluate(inputs, symbol, interval, name, overrides, FOLDS[0], FOLDS[-1])
        blocks = [portfolio([t for t in trades if left <= t["exit_time"] < right])
                  for left, right in zip(FOLDS, FOLDS[1:])]
        row = dict(symbol=symbol, interval=interval, stage="development", strategy=name, overrides=overrides,
                   **portfolio(trades), block_trades=[b["trades"] for b in blocks],
                   block_returns=[b["return_pct"] for b in blocks])
        row["enough_trades"] = row["trades"] >= 60 and min(row["block_trades"]) >= 8
        row["positive_blocks"] = sum(x > 0 for x in row["block_returns"])
        row["dev_pass"] = (row["enough_trades"] and row["positive_blocks"] >= 3 and row["pnl_usdt"] > 0
                           and row["win_pct"] >= 55)
        rows.append(row)
    winner = max(rows, key=selection_key)
    name, overrides = winner["strategy"], winner["overrides"]
    print(f"{symbol} {interval} frozen: {name} {overrides} (development pass={winner['dev_pass']})", flush=True)
    return rows + check_holdout(directory, symbol, interval, winner)


def earlier_btc_results(directory):
    start, second_year, end = (utc_ms(date) for date in ("2024-01-01", "2025-01-01", "2026-01-01"))
    symbol, interval, name = "BTCUSDT", "1h", "SPIKE_FADE"
    overrides = {"ATR_SL_MULTIPLIER": 4.0, "RB2_RISK_REWARD_RATIO": 0.75}
    inputs = study_inputs(directory / "btc-2024-2025", symbol, interval, end, utc_ms("2023-12-01"), end)
    trades = evaluate(inputs, symbol, interval, name, overrides, start, end)
    windows = (("2024", start, second_year), ("2025", second_year, end), ("2024-2025", start, end))
    return [dict(symbol=symbol, interval=interval, stage=label, strategy=name, overrides=overrides,
                 **portfolio([t for t in trades if left <= t["exit_time"] < right]))
            for label, left, right in windows]


def save_results(rows, path):
    frame = pd.DataFrame(rows)
    frame["overrides"] = frame.overrides.map(lambda overrides: json.dumps(overrides, sort_keys=True))
    write_csv(frame, path, float_format="%.8f")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--data-dir", required=True, type=Path, help="Directory for validated exchange snapshots")
    parser.add_argument("--output", required=True, type=Path, help="Write study metrics as CSV")
    parser.add_argument("--workers", type=int, choices=range(1, 5), default=1)
    parser.add_argument("--earlier-btc", action="store_true",
                        help="Run the separate 2024–2025 check of the fixed BTC 1h observation candidate")
    args = parser.parse_args()
    args.data_dir.mkdir(parents=True, exist_ok=True)
    if args.earlier_btc:
        save_results(earlier_btc_results(args.data_dir), args.output)
        return
    tasks = []
    for symbol in SYMBOLS:
        quarters = snapshot(args.data_dir, symbol, "15m")
        hours = snapshot(args.data_dir, symbol, "1h")
        fields = {"open": "first", "high": "max", "low": "min", "close": "last", "volume": "sum"}
        aggregated = quarters.groupby(quarters.open_time // INTERVALS["1h"]).agg(fields)
        if not np.allclose(aggregated.to_numpy(), hours[list(fields)].to_numpy(), rtol=1e-12, atol=1e-12):
            raise ValueError(f"{symbol} 15m bars disagree with native hourly OHLCV")
        snapshot(args.data_dir, symbol, "funding")
        tasks.extend((args.data_dir, symbol, interval) for interval in INTERVALS)
    with ProcessPoolExecutor(max_workers=args.workers) as pool:
        rows = [row for market in pool.map(study_market, tasks) for row in market]
    save_results(rows, args.output)


if __name__ == "__main__":
    main()
