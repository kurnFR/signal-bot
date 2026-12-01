# Strategies

This guide describes the strategy library, its validation workflow and the available holdout evidence. [Engineering rules](ARCHITECTURE.md#8-engineering-rules)

## 1. Library

The registry contains 12 rule families with an inverse for each, 16 RetailBot2 keys, and one standalone ML generator. All 41 built-in keys use the shared simulator. The generator also requires an eligible model for paper use.

| `NAME` | Idea | Extra data it needs |
|---|---|---|
| `confluence_reversal_v1` | Fade exhaustion: RSI extreme, price at support/resistance, elevated volume, MACD turning | none |
| `breakout_continuation_v1` | Trade with a decisive break of a rolling high/low | none |
| `trend_ema_v1` | Fast/slow EMA crossover confirmed by MACD | none |
| `trend_alignment_v1` | EMA crossover only when the higher-timeframe (daily) trend agrees | higher-timeframe join (not for the daily timeframe itself) |
| `fibonacci_retracement_v1` | Pullback into the 61.8–78.6% zone of an EMA-defined trend | none |
| `smc_liquidity_sweep_v1` | Wick sweeps beyond a swing high/low, then rejects back inside | none |
| `supply_demand_v1` | Base candle plus displacement marks a zone; trade the retest | none |
| `double_pattern_v1` | Double top/bottom with neckline-break confirmation | none |
| `funding_extreme_reversal_v1` | Fade crowded positioning when futures funding is extreme | funding rate |
| `confluence_ensemble_v1` | Weighted vote of six components (RSI, trend, MACD, volume, S/R, funding) | funding rate |
| `pairs_ratio_v1` | Z-score of the price ratio to a base leg (default `BTCUSDT`) reverting to its mean | second symbol's data |
| `volatility_breakout_v1` | Breakouts filtered by expanding volatility and a trend regime | none |

The dashboard stores custom JSON rules in the `custom_strategies` database table. The import tool can load legacy definitions from `custom_strategies.json`.

## 2. Guidance

- **Check costs against the move being traded.** The December 2026 intraday audit tested 86 existing configurations per market and timeframe through November 29. Each of the four development-selected candidates lost money on holdout at both standard and reduced costs. [XAUUSDT and BTCUSDT audit](XAU_BTC_INTRADAY_AUDIT.md)
- **Freeze parameter choices before testing on unseen data.** Parameter optimization can select strategies that benefited from chance during development.
- **Revalidate archived results with current calculations.** The two historical holdout results in section 4 used earlier versions of the indicator and accounting code.

## 3. Validation workflow

Run these in order for each candidate (symbol, timeframe, market, strategy). Research commands only ever read the oldest 80% of history.

```bash
# 1. Explore on train
python -m backtest.run_backtest --symbol ETHUSDT --timeframe 1d --market spot --strategy confluence_ensemble_v1
python -m backtest.report       --symbol ETHUSDT --timeframe 1d --strategy confluence_ensemble_v1
python -m backtest.pnl_report   --symbol ETHUSDT --timeframe 1d --strategy confluence_ensemble_v1 --capital 5000 --risk-pct 1

# 2. Optional parameter search, then confirm a specific combination is stable across folds
python -m backtest.optimize     --symbol ETHUSDT --timeframe 1d --strategy confluence_ensemble_v1 --min-trades 20 --top-n 10
python -m backtest.walk_forward --symbol ETHUSDT --timeframe 1d --strategy confluence_ensemble_v1 --folds 4 --override KEY=VALUE

# 3. Single-use holdout check. Only after the combination is fully decided.
python -m backtest.run_holdout_check --symbol ETHUSDT --timeframe 1d --strategy confluence_ensemble_v1 --confirm
```

What to look for in walk-forward: the edge should hold, ideally strengthen, into the most recent fold. A strong middle with a collapsing latest fold is a warning sign, and a candidate showing it should not be spent on a holdout check.

The dashboard's **Run all strategies** (Battle Royale) ranks every variant on one symbol/timeframe/segment, requiring positive expectancy and profit factor of at least 1.0 to reach the podium. That is a screening aid; it does not replace the holdout check.

## 4. Archived results that passed holdout

| Strategy | Market | Result on the holdout segment |
|---|---|---|
| `confluence_ensemble_v1` | `ETHUSDT` spot, 1d | +0.494 R average, 9 trades, 44.4% win rate, profit factor 1.85 |
| `pairs_ratio_v1` | `BNBUSDT` futures, 1d (`PAIRS_ZSCORE_LOOKBACK_BARS=50`, `PAIRS_ZSCORE_ENTRY_THRESHOLD=1.5`, trailing stop on, `TRAIL_ACTIVATION_R=1.0`, `TRAIL_DISTANCE_ATR_MULT=2.0`) | +0.711 R average, 16 trades, 43.75% win rate, profit factor 2.10, max drawdown 6.67 R. Walk-forward profitable in 4 of 4 folds |

The BNB ratio result uses synthetic OHLC bounds and single-instrument accounting. A tradable spread requires position sizes, fills, fees and funding for each leg.

## 5. Adding a strategy

1. Create `backtest/strategies/<name>.py` with a `NAME` constant, `run(df, params) -> list[trade]` and `run_inverse(df, params)`, delegating execution to `simulate()`.
2. Add the module to `_MODULES` in `backtest/strategies/__init__.py`. The inverse variant and the CLI/UI choices follow automatically.
3. Put new tunables in `backtest/params.py` (`BASE_PARAMS`) and `config.py`.
4. If it needs funding, a higher timeframe, or a second symbol, add its name to `FUNDING_STRATEGIES`, `TREND_ALIGNMENT_STRATEGIES` or `PAIRS_STRATEGIES` in the same `__init__.py`. That data join is applied separately in `run_backtest.py`, `walk_forward.py`, `optimize.py`, `run_holdout_check.py`, `web/routes/backtest.py` and `paper/engine.py`, so check each place handles the new name. Missing it makes the extra-data component silently contribute nothing.
5. Test it for lookahead (mutate future bars, recompute, assert earlier trades are identical) and with a hand-built fixture before trusting any real-data result.

## 6. RetailBot2 mirror: fidelity, execution drift, and COMPOSITE

The 16 RetailBot2 keys (`BB_REV`, `DBL_PAT`, `RSI_CTR`, `MA_WHIP`, `SR_TRAP`, `MACD_DIV`, `SPIKE_FADE`, `COMPOSITE`, each plus `_INV`) live in `backtest/strategies/retail_death_trap.py`. That file was originally a mirror of the live implementations in the now-deleted `paper/retailbot2.py` (`RetailStrategyEngine.strat_*`); the mirror is now the implementation of record. Signal fidelity was verified bar-for-bar against live in step 2 (`tests/test_retailbot2_mirror_fidelity.py`, since retired with the worker); the live-free properties are pinned in `tests/test_retailbot2_mirror_guards.py`: same signal bars, same direction, same signal-close risk math (entry = signal-bar close, risk = ATR x 1.5, target = risk x 2.0). Warmup: the mirror guards on `row.name` (RSI/MA 48, SR 58, MACD 68, BB 28, DBL 68, SPIKE 28).

What the mirror does **not** reproduce is live execution. Backtest/paper results for these strategies are therefore not live results:

| | Retired live worker (`paper/retailbot2.py`, deleted) | Mirror / paper engine (`backtest/simulate.py`, `paper/engine.py`) |
|---|---|---|
| Entry | Signal-bar close | Next-bar open |
| Costs | Gross PnL by default (no fees/slippage) | 0.1% fee + 0.05% slippage per side |
| Exit | No trailing stop, no timeout | 200-bar timeout (and trailing stop unless Pure TP/SL mode, which removes trailing/timeout only -- not the entry/cost drift) |
| Re-entry | 1 trade per symbol/mode + 2h cooldown | Re-entry on the next bar after a signal |

`double_pattern_v1` (neckline-break confirmation) and `DBL_PAT` (level-triggered double top/bottom, `pattern_tolerance` 0.002) are deliberate variants, not duplicates -- keep both.

**COMPOSITE decision.** The mirror vote rule matched the retired live worker exactly, including ties going LONG (the mirror's `_composite_long` is `votes_long >= votes_short`). But COMPOSITE is research-only: the retired worker forced it disabled (`historical_only` in `web/routes/research_routes.py`) and never executed it, so paper trading must not either. `paper/engine.py` (`COMPOSITE_PAPER_FORBIDDEN`) rejects COMPOSITE / COMPOSITE_INV deployments in `set_paper_config` and skips any such row in the entry-evaluation loop, while leaving COMPOSITE in the backtest catalog for research. An already-open COMPOSITE position, if one ever existed, still gets Phase 1 exit management.

**RSI thresholds.** Retail uses 35/65 (`RB2_RSI_OVERSOLD` / `RB2_RSI_OVERBOUGHT` in `backtest/params.py`); the `RSI_OVERSOLD=30` / `RSI_OVERBOUGHT=70` keys in `BASE_PARAMS` are generic-strategy keys used by `confluence_reversal_v1` (`backtest/strategies/mean_reversion.py`) and `confluence_ensemble_v1`. The mirror never reads them. Shared-key overrides (`RSI_OVERSOLD`, `RSI_OVERBOUGHT`, `ATR_PERIOD`, `RISK_REWARD_RATIO`) are translated to `RB2_*` by `retailbot2_param_overrides()` on every retail param path (paper engine, backtest run endpoint, optimize, walk-forward, holdout check).
