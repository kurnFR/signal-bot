# XAUUSDT and BTCUSDT intraday strategy audit

**The December 1, 2026 audit found no configuration to promote for either contract on either timeframe.** Across 344 development runs, six made money after costs. Five of those had 15 or fewer trades. The sixth, BTC 1h daily-trend alignment, won 18 of 46 and made 0.90%. Every configuration chosen for the final test lost money.

## Results on unseen candles

October 1 through November 29, 2026, UTC. Each row starts with an independent 10,000 USDT account. A win is a trade with positive P&L after fees, slippage and settled funding. Profit factor divides the sum of winning USDT amounts by the absolute sum of losing amounts. Drawdown uses closed-trade equity.

| Contract | Bars | Frozen library key | Net wins | Win rate (95% Wilson interval) | Net P&L | Return | Profit factor | Max drawdown |
|---|---|---|---:|---:|---:|---:|---:|---:|
| XAUUSDT | 1h | `MACD_DIV` | 15 / 33 | 45.5% (29.8–62.0%) | −581.32 USDT | −5.81% | 0.384 | 6.12% |
| XAUUSDT | 15m | `volatility_breakout_v1` | 3 / 22 | 13.6% (4.7–33.3%) | −685.54 USDT | −6.86% | 0.007 | 6.86% |
| BTCUSDT | 1h | `DBL_PAT` | 13 / 22 | 59.1% (38.7–76.7%) | −159.75 USDT | −1.60% | 0.684 | 2.83% |
| BTCUSDT | 15m | `SPIKE_FADE` | 13 / 24 | 54.2% (35.1–72.1%) | −250.97 USDT | −2.51% | 0.588 | 3.75% |

The intervals describe sampling uncertainty under independent trades. Dependence between trades in the same market regime can widen that uncertainty. Cash has a 0% return in this comparison.

| Contract / bars | Exact overrides to library defaults | Development wins / trades | Development return | Profitable two-month blocks | Holdout return at half costs | Holdout return at 1.5× costs |
|---|---|---:|---:|---:|---:|---:|
| XAU 1h | `ATR_SL_MULTIPLIER=4.0`, `RB2_RISK_REWARD_RATIO=0.75` | 68 / 115 | −6.52% | 2 / 4 | −3.85% | −7.63% |
| XAU 15m | `VOL_BREAKOUT_ATR_EXPANSION_MULT=1.5`, `VOL_BREAKOUT_RISK_REWARD_RATIO=1` | 13 / 89 | −23.30% | 0 / 4 | −3.76% | −9.85% |
| BTC 1h | `ATR_SL_MULTIPLIER=4.0`, `RB2_RISK_REWARD_RATIO=0.75` | 51 / 85 | −4.45% | 2 / 4 | −0.63% | −2.52% |
| BTC 15m | `ATR_SL_MULTIPLIER=3.0`, `RB2_RISK_REWARD_RATIO=1.0` | 37 / 72 | −8.90% | 1 / 4 | −0.30% | −4.58% |

BTC 1h illustrates the cost of targeting hit rate alone. Its stop was four ATR and its target three ATR. With fills exactly at those levels, it needs 57.1% winners just to break even before costs. It won 59.1% on holdout and earned only 0.68 USDT per USDT lost after costs. On 15m the median development ATR was 0.163% for gold and 0.279% for BTC, against approximately 0.30% modeled round-trip friction. ATR was smaller than that friction on 89.3% and 55.7% of bars respectively.

I independently reconciled the fills, position sizes, fees, funding, R multiples and ending equity for all 101 base-cost holdout trades. On BTC 1h the underlying price moves earned **32.29 USDT** before trading costs. Slippage cost **64.87 USDT**, fees cost **129.74 USDT**, and the strategy received **2.56 USDT** in funding. Its average net winner was 0.47 times the size of its average net loser.

The frozen rules also differ in what triggers entry. `MACD_DIV` looks for two successive price pivots that diverge from the MACD histogram. `DBL_PAT` looks for two similar highs or lows and a move away from that level. The separate `double_pattern_v1` requires a neckline break. `SPIKE_FADE` looks for an opposite-color confirmation after an unusually large candle body. `volatility_breakout_v1` requires a fresh channel break with volume, an expanding ATR and price on the trend side of its EMA. Lo, Mamaysky and Wang evaluated whether chart patterns alter the distribution of subsequent daily stock returns. Applying a double pattern to hourly BTC adds instrument, horizon and execution assumptions that the holdout measures here. [Lo, Mamaysky and Wang](https://onlinelibrary.wiley.com/doi/10.1111/0022-1082.00265)

## Data, selection and execution

- Gold is the Binance USDT-settled `XAUUSDT` gold perpetual. BTC is the Binance USD-M `BTCUSDT` perpetual. The results apply to these contracts. The common window starts after XAU became available across eligible markets. Gold trades around the clock on Binance, with a different index and mark-price process when the underlying market closes. Broker XAUUSD, gold tokens and BTC spot each need their own prices, hours and execution costs. [Binance contract description](https://www.binance.com/en/learn/binance-futures-tradfi-perpetual-contracts)
- The runner downloads native 15m and 1h candles and settlement rates with their exchange mark prices through public REST calls. Per contract it checked 31,488 quarter-hour and 7,872 hourly candles from January 6 through November 29. No bars were missing or duplicated. Aggregating the 15m series reproduced every hourly OHLC value. Funding includes one preceding day for the backward signal join, giving 987 BTC and 1,973 gold events. Both Binance sources omit the June 24 04:00 UTC gold settlement slot. The study uses the published events without inventing a payment for that slot. [Binance market data API](https://developers.binance.com/docs/derivatives/usds-margined-futures/market-data/rest-api/Get-Funding-Rate-History) · [Binance June gold funding archive](https://data.binance.vision/data/futures/um/monthly/fundingRate/XAUUSDT/XAUUSDT-fundingRate-2026-06.zip)
- January 6–31 warmed up indicators. February–September supplied four consecutive two-month development blocks. Signals and exits were bounded at September 30 and the final test started flat on October 1 with all earlier candles available for warm-up. Positions could span internal development blocks and were attributed to their exit block. Daily confirmation used a completed UTC day's close. Its 50-day slow EMA had only 26 daily observations at the start of development. The separate BTC retrospective below used earlier history.
- The 36 directly testable single-contract rule keys comprise 22 ordinary and inverse keys and 14 RetailBot2 keys. For each of the 22, the screen tested the default and a 1R target with a 0.5% minimum ATR, or 1.5× ATR expansion for `volatility_breakout_v1`. For each retail key it tested defaults, a 3 ATR stop with a 1R target, and a 4 ATR stop with a 0.75R target. This gives 86 configurations per cell. The other five registry keys comprise two synthetic pairs variants, two research-only COMPOSITE keys and the independent ML generator, which needs a separately validated model. The active custom-strategy table had no definitions. The three legacy file definitions were RSI threshold variants. No strategy was added.
- Development eligibility required at least 60 trades, at least eight exits in each block, three profitable blocks, at least 55% net wins and positive total P&L. With zero qualifiers, the runner froze one diagnostic per cell using sample sufficiency, profitable-block count, median block return, total return and wins, in that order. The final test required a development pass, 30 trades, at least 55% net wins, and positive base and stressed P&L. The holdout never chose a runner-up. Searching many combinations on one period increases selection bias. [Bailey et al., *The Probability of Backtest Overfitting*](https://scholarworks.wmich.edu/math_pubs/42/)
- Signals use closed candles and enter at the next open. Fixed stops and targets include gap fills and give the stop precedence on ambiguous intrabar touches. Trailing is disabled, the timeout is 200 bars, and the last bar closes any remaining position. Base costs are the project's 10 bp fee and 5 bp adverse slippage **per side**. Both rates were scaled together for sensitivity. Funding uses exchange timestamps strictly after entry through the modeled exit, with a positive rate paid by longs. The account risks up to 0.5% of current equity on fill-to-stop distance and caps entry notional at 1× equity. Fees and gaps can increase realized losses. These are simulation assumptions. The study uses fractional quantities and omits queue position, tick/lot rounding, intrabar equity excursions and account-specific discounts. [Binance fee calculation](https://www.binance.com/en-AU/support/faq/detail/360033544231)

## Calculation and strategy findings

| Finding | Effect and action |
|---|---|
| **Corrected** entry risk after slippage | Backtest R used the quoted entry-to-stop distance while paper sizing used the fill. Both now use fill-to-stop distance for R. Long and short fixtures independently reconcile net P&L and a 50 USDT risk budget. |
| **Corrected** funding-event provenance | The optional mark-price stream and REST settlements share a table. A stream quote could be charged as a payment, overwrite a settlement or move the collector watermark. Settlement reads, rate joins and the watermark now exclude quotes. REST rows take precedence on timestamp collisions. Both synthetic ratio runners identify themselves on every entry path. |
| **Corrected** indicator initialization | Shared RSI and ATR now start with the first complete arithmetic mean before Wilder smoothing. Flat RSI is neutral at 50. RetailBot2 deliberately uses its historical rolling-average RSI/ATR. Previously persisted feature rows and saved backtests retain their historical values. Rebuild affected features and regenerate evidence before comparing old runs to these calculations. [Wilder RSI calculation](https://www.fidelity.com/bin-public/060_www_fidelity_com/documents/learning-center/trading-with-momentum-transcript.pdf) |
| **Corrected** pattern timing | A new or replaced double-pattern neckline could miss a genuine break or fire on a change of threshold. Both closes are now checked against the same current neckline. A supply/demand zone expired one candle late and now expires before a retest can be signaled. |
| **Open** incomplete production funding | At the initial audit read the local table contained 346 BTC funding rows across multiple years and zero XAU rows. The normal simulator can accept partial histories and substitute zero funding for missing intervals. Add per-contract cadence coverage to saved runs and promotion checks. Reconcile ambiguous legacy rows against exchange settlements and backfill XAU 15m candles and settled funding before comparing dashboard results. |
| **Open** strategy configuration and warm-up | Several generic strategies read persisted ATR, RSI or MACD columns, so changing a feature-period key at run time can leave the feature unchanged. The usual Studio/CLI holdout also starts strategy-specific EMAs, pivots and daily confirmation from a sliced series. Expose only consumed keys or recompute parameterized features. Pass earlier history for indicator warm-up with explicit trade-window bounds, as the study runner does. |
| **Open** paper reproducibility | Paper exit accounting uses server cost constants and sizes from allocated capital. The research curve compounds equity under a per-trade notional cap. Paper also replays the recent window for non-retail entries, so hypothetical historical positions can suppress a current signal even while the paper book is flat. Persist fill costs and sizing policy per position and compare entry decisions and fills prospectively. |

As a causality check, the February 2026 default-rule runs were repeated with five days of altered March OHLCV appended. All trades through February were identical for each of the 36 keys on BTC 1h and gold 15m. The comparison covered 435 and 1,336 trades respectively. Two BTC rules produced no trades on that slice. This check addresses future-bar sensitivity on these fixtures. Intrabar order sequence still requires finer market data.

## Earlier BTC history

BTC 1h `SPIKE_FADE` with `ATR_SL_MULTIPLIER=4.0` and `RB2_RISK_REWARD_RATIO=0.75` was the only BTC configuration with positive development P&L and at least 55% winners. It won 10 of 15 development trades for +0.73% and was too sparse for holdout selection. On December 1 the same settings were tested against two earlier calendar years with December 2023 as warm-up, the same base costs and 2,289 published funding events including warm-up. This was a separate retrospective on one configuration.

| BTC 1h period | Net wins | Win rate | Net P&L | Return | Profit factor | Max drawdown |
|---|---:|---:|---:|---:|---:|---:|
| 2024 | 12 / 28 | 42.9% | −490.65 USDT | −4.91% | 0.437 | 6.10% |
| 2025 | 13 / 28 | 46.4% | −399.60 USDT | −4.00% | 0.493 | 5.22% |
| 2024–2025 combined | 25 / 56 | 44.6% | −870.65 USDT | −8.71% | 0.463 | 10.68% |

Each annual row sizes the year's trades from 10,000 USDT. The combined row compounds continuously. The larger sample lost money in both years.

## Research worth pursuing

1. **Measure BTC execution costs before tuning more exits.** Even the best-looking small BTC development sample lost money on the earlier-history check. Record executable bid/ask quotes at each prospective signal, venue fee tier, and modeled versus achievable entry and exit prices. Use those observations to calibrate the existing cost sensitivity tool.
2. **Gold needs a session and cost check first.** The 15m `smc_liquidity_sweep_v1` variant won 10 of 13 development trades for +0.78%, all in February–March. Its settings were `SMC_RISK_REWARD_RATIO=1` and `VOLATILITY_THRESHOLD_PCT=0.5`. Record spreads and slippage separately during underlying market hours and off-hours. A session filter can be evaluated on the existing breakout and sweep keys using new dates. Osler's FX order evidence motivates testing both reversals at levels and acceleration after a break. Whether rolling gold or BTC levels capture those effects is an empirical question. [Osler, Federal Reserve Bank of New York](https://www.newyorkfed.org/research/staff_reports/sr125) · [Binance gold pricing](https://www.binance.com/en/learn/binance-futures-tradfi-perpetual-contracts)
3. **Keep the existing strategy families.** The library already expresses trend following, breakout, reversal, divergence and chart-pattern hypotheses. Published time-series momentum evidence uses a 12-month signal across futures and forwards. It supplies a rationale for a trend benchmark, while the intraday crossover still needs independent evidence. Bollinger describes band touches as relative price information and calls for confirmation. The library's touch-based `BB_REV` consequently needs its own validation. [Moskowitz, Ooi and Pedersen](https://www.aqr.com/Insights/Research/Journal-Article/Time-Series-Momentum) · [John Bollinger's rules](https://www.bollingerbands.com/bollinger-band-rules)

## Reproduction

From the repository root, the command below downloads six CSV inputs to the specified directory and runs the registered strategies locally. The output includes all 344 development trials and three cost scenarios for each frozen candidate. The saved evidence includes losing and zero-trade configurations. [Complete results](XAU_BTC_INTRADAY_RESULTS.csv) · [Study runner](../backtest/intraday_audit.py)

A second run reproduced every trade count, win rate and P&L across all 356 rows. The focused Python suite passed 339 tests. Two archived BNB/BTC tests skipped because their historical fixture was unavailable. All 375 frontend tests and three browser workflows passed.

```bash
python -m backtest.intraday_audit --data-dir /tmp/xau-btc-nov2026 --workers 4 --output /tmp/xau-btc-nov2026-results.csv
python -m backtest.intraday_audit --earlier-btc --data-dir /tmp/xau-btc-nov2026 --output /tmp/btc-earlier-results.csv
```

| Input CSV | SHA-256 of snapshot |
|---|---|
| BTCUSDT-15m.csv | `49f76184f36550e38af3015825b078e18e85fc48ad20ee089f0325242502657d` |
| BTCUSDT-1h.csv | `10c9a18c330bf56f3b3d0329acf344203096042642d5b36021307aa2dcb49c82` |
| BTCUSDT-funding.csv | `452bb72850df6036cf144ad58dd515c58d8aca36d37245df9504a0f924224406` |
| XAUUSDT-15m.csv | `27c8d38774e913127016823736c63315f69a039ee5878b93843499e877920054` |
| XAUUSDT-1h.csv | `5b6f29502654ff0259b898201a4678ac3647acbb0aca02db48cc4e21ece8afd9` |
| XAUUSDT-funding.csv | `db0732a4054abf4043e75dc6d253e72d556f3bf5f6f224f28fefe222cfa90a0f` |
| btc-2024-2025/BTCUSDT-1h.csv | `99f7648a1649b66a95d08cd1946a194d93450f3b63997bc6448f0fd7033c815c` |
| btc-2024-2025/BTCUSDT-funding.csv | `15eeecfd6cbf2c23515c4d0ce376c9b36515ae2179359c96709df146051d683c` |
