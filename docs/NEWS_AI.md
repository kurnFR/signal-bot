# News AI Signals

An overlay that reads crypto news and the macro-economic calendar, asks an LLM for a structured directional view, and, when confidence is high enough and the guardrails pass, opens a **paper** position. It cannot be backtested (there is no point-in-time news history), so it is validated forward only, in paper trading.

```
news poller ─┐
             ├▶ news_events ─▶ LLM reasoning ─▶ news_ai_signals ─▶ guarded execution ─▶ paper position + Telegram
calendar ────┘   (relevance-filtered)  (structured JSON)
```

## 1. Components

| Stage | Module | What it does |
|---|---|---|
| News ingest | `collectors/news_poller.py` | CryptoPanic when `CRYPTOPANIC_API_KEY` is set, otherwise free RSS feeds; stores `news_events` (poll every 120 s) |
| Calendar ingest | `collectors/econ_calendar_poller.py` | Finnhub economic calendar when `FINNHUB_API_KEY` is set, otherwise the free ForexFactory weekly feed; keeps events at or above `ECON_CALENDAR_MIN_IMPACT` (default `medium`); poll hourly |
| Reasoning | `ai/news_strategy_engine.py` | For each symbol with an **active paper config**, selects recent relevant events (keyword and recency filter, at most 15 per symbol) and requests structured JSON: bias, confidence 0–100, reasoning, invalidation condition, time horizon, and trade timing |
| Execution | `ai/news_execution.py` | Turns eligible signals into paper positions (strategy name `news_ai_overlay`) |
| Runner | `run_news_ai.py` | Runs the pollers, the reasoning loop (every 300 s) and the execution loop (every 60 s) |

## 2. Guardrails

A signal becomes a position only when all of these hold. Anything else is recorded with a `skip_reason`.

1. **Confidence** at least `NEWS_AI_MIN_CONFIDENCE` (default 75) and bias is not neutral.
2. **No pre-release trading.** If the signal is `wait_for_reaction` and the scheduled macro event has no actual value yet, it is left pending and retried next cycle.
3. **No stacking.** If a technical strategy already has an open position on that symbol, market and timeframe, the signal is blocked (`confluence_blocked`).
4. **Daily cap:** at most `NEWS_AI_MAX_TRADES_PER_DAY` (default 3) news trades per UTC day.
5. **Circuit breakers:** the same account-wide guard the technical strategies use (`paper/circuit_breaker.py`): max concurrent positions, max daily loss, emergency stop.
6. **Market data available** for ATR on that symbol/market/timeframe.
7. **Atomic claim.** Each signal is claimed in the database, so several workers cannot open it twice. A crash releases the claim after 10 minutes for a retry.

## 3. Trade construction

Entry is the latest close (no same-candle lookahead). The stop is `NEWS_AI_STOP_ATR_MULT` × ATR (default 1.5). The target is an R-multiple chosen by the model's time horizon (`NEWS_AI_TP_R_MULTIPLE`: scalp 1.5, intraday 2.0, swing 3.0; default 2.0). Capital and risk per trade mirror the symbol's technical paper config (fallback: $1,000 and 0.5%), and sizing and costs go through `backtest/accounting.py`. A distinct Telegram template (`send_news_signal_alert`) marks these alerts as news-driven.

## 4. Configuration

| Setting | Default | Purpose |
|---|---|---|
| `LLM_PROVIDER` | `9router` | `9router`, `openrouter` or `anthropic` |
| `NINEROUTER_*`, `OPENROUTER_*`, `ANTHROPIC_*` | see `config.py` | API key, base URL and model for the chosen provider |
| `NEWS_AI_MIN_CONFIDENCE` | 75 | Minimum confidence to act |
| `NEWS_AI_MAX_TRADES_PER_DAY` | 3 | Daily cap |
| `NEWS_AI_STOP_ATR_MULT` | 1.5 | Stop distance |
| `NEWS_POLL_INTERVAL_SECONDS` | 120 | News poll |
| `ECON_CALENDAR_POLL_INTERVAL_SECONDS` | 3600 | Calendar poll |
| `NEWS_AI_POLL_INTERVAL_SECONDS` | 300 | Reasoning loop |
| `NEWS_AI_EXECUTION_POLL_INTERVAL_SECONDS` | 60 | Execution loop |

The reasoning loop does nothing until at least one paper config is active, and nothing happens without an LLM key for the selected provider.

## 5. Dashboard and API

**News AI Signals** tab, backed by `GET /api/news/stats`, `/api/news/signals` and `/api/news/events`. Tables: `news_events`, `news_ai_signals` (created by `migrate_news_events.sql` and `migrate_news_execution.sql`).

## 6. Using it safely

Run it in paper trading first and judge it on forward results, not on how plausible the model's reasoning reads. Start from the defaults; raise the confidence threshold rather than the daily cap if signals look noisy. Keep the circuit breakers enabled.


## 7. Market-risk intelligence follow-up (draft PR #839)

The following safeguards are under development and must pass regression and
operator review before rollout. This section supersedes the earlier guardrail
and fallback descriptions where they conflict.

- Crypto news is **watch-only** until independent verification and reaction
  confirmation are implemented. Execution records `news_evidence_unverified`
  or `systemic_risk_watch_only`; model confidence cannot override this.
- Duplicate headlines and canonical article URLs are grouped within the AI
  input batch. Report counts and article hosts are metadata, never proof of
  independence or truth. No remote article URLs are fetched by this module.
- Closed candle data must be fresh, with grace capped at the smaller of 120
  seconds and one quarter of the timeframe. Initial shock thresholds are
  2 ATR for absolute candle move and 3 times median previous 20-candle volume.
  These are uncalibrated development defaults.
- The existing settled funding history is read using a bounded 12-hour lookback
  ending at the latest closed candle's close time. Missing/failed queries are
  unknown, not zero. Historical settlement does not establish liquidation or OI.
- Open interest reuses the existing `open_interest` table via a bounded read-only
  70-minute query ending at the closed candle timestamp. The latest observation
  must be at most five minutes old; the baseline must be at or up to five minutes
  before one hour earlier. Changes use base/contract units, not quote notional.
  Missing, stale or invalid evidence is unknown. This is an initial tolerance,
  not a calibrated strategy parameter. Database event timestamps do not establish
  historical ingestion availability; full replay needs point-in-time archives.
- Actual liquidation data remains unavailable: the legacy WebSocket collector is
  deprecated. Estimated heatmaps must not be substituted for executed liquidations.
- Macro release timestamp, actual value and freshness are checked independently
  of model timing. Reaction-dependent signals remain blocked; inactive technical
  configurations no longer receive default capital.
- Existing data is not a point-in-time historical news archive. Full replay,
  independent source verification, live OI coverage validation, liquidation, ETF and whale collectors,
  durable risk evidence and risk-alert UI/Telegram remain outstanding.

Do not deploy or enable real-money trading as part of this change.


### Risk evaluation persistence (migration 042)

The draft adds `news_risk_evaluations`, an append-only first-observed snapshot
per symbol/market/timeframe, event-ID batch, candle timestamp and disposition.
It records market context, source metadata, evidence limitations and parsed
model output even for neutral decisions or unavailable context/model responses.
A duplicate evaluation key leaves the original snapshot unchanged.
A model candidate is not execution authorization; crypto watches remain blocked.
This is an evaluation audit record, not yet a complete point-in-time archive or
a durable reaction lifecycle. Production grants for the existing application
identity and retention policy require operator review before deployment.


### Risk history API and Modern UI

Authenticated roles can read `GET /api/news/risk-evaluations` with
`limit` (1–100), optional `symbol`, `status` and `before_id` filters.
The response contains `evaluations` and `next_before_id`; pagination is
descending by immutable ID. Evaluation timestamps are explicit UTC ISO strings.
The route does not initiate evaluation, delivery, or execution.

The News AI workspace includes a Market Risk Intelligence panel. Load history
on demand, filter by symbol/status, navigate older observations, and expand
source and market evidence. Unavailable metrics are displayed as Unknown;
timestamps are rendered in WIB. A failed risk-history request does not replace
the existing News AI operational summary. No verification override or trading
action is exposed by this panel.


### Post-evaluation reaction observer (migration 043)

The News AI supervisor includes an observation-only worker using the existing
pause control. Each eligible watch is evaluated against the first three fully
closed contiguous candles starting at or after the evaluation timestamp.
The worker waits four timeframe durations plus bounded ingestion grace (the
smaller of 120 seconds or a quarter of the timeframe). It measures return and
signed movement in units of the original snapshot ATR; a move of at least one
ATR is material. These initial thresholds are not calibrated.

Terminal outcomes are aligned, opposed, direction_observed, no_material_move,
or insufficient_data. Missing candles, invalid ATR or incomplete windows never
establish alignment. Supported timeframes are 1m, 5m and configured TIMEFRAMES.
Each evaluation gets at most one stored reaction; repeated writes retain the
first outcome. Reactions can be retrospective if the worker was offline; this
is not proof that the data was available at the historical decision time.

The authenticated risk-history API and Modern UI show stored observations.
Reactions do not verify news claims, authorize execution, open paper positions,
or send Telegram. Existing crypto watch-only execution gates are unchanged.
Migration, database grants, data retention and runtime acceptance still require
validation before deployment.


### Optional Telegram Market Risk Watch

The risk digest is independent of entry/exit alerts. It reuses the durable
Telegram outbox as an operational event, with an hourly UTC deduplication key,
a maximum of three distinct pairs and the newest 100 evaluations from the
current hour and preceding 15 minutes (whichever interval is shorter).
Only systemic headline candidates or observed price/volume shocks qualify.
It is a sampled digest, not exhaustive or guaranteed immediate delivery.

Both the News AI supervisor and outbox worker require
`NEWS_RISK_TELEGRAM_ENABLED=1`; default is disabled. Existing outbox enqueue,
environment and explicit saved Telegram authorization gates remain required.
Queued risk digests expire five minutes after enqueue. At dispatch, disabled,
unauthorized, expired or already-attempted risk events are dead-lettered.
Risk digests get one transport attempt, including on confirmed rejection or
ambiguous response; this trades delivery completeness for duplicate avoidance.
The existing outbox retry policy for other events is unchanged.

Messages distinguish unverified news, observed metrics and unknown actual
liquidations, with no entry instructions or execution authorization. No new
Telegram credentials, users, destinations or systemd services are required.
A rollout must update the scheduler and dispatcher together and keep the new
flag disabled until operator acceptance. The environment flag remains a hard ceiling; the Modern UI toggle is a separate saved operator preference. No production messages are sent by unit tests.


### Source provenance and watch observation performance

The evaluator records collector origin (aggregator, media RSS, calendar
provider, or unknown), the reported article/feed hosts and explicit
`claim_verified=false`. These are provenance labels, not proof of publisher
identity, independent corroboration, or factual verification. No source URL
is fetched automatically. Crypto evaluations remain observation-only.

Authenticated users can read `GET /api/news/risk-performance`, with a 1–90 day
evaluation window, optional symbol and timeframe filters. The report groups
persisted watch evaluations by symbol, market and timeframe; reactions recorded
after the requested observation cutoff are excluded. Counts are pooled before
calculating totals, rather than averaging pair percentages.

- Observation coverage = stored reaction count / watch evaluation count.
  Insufficient-data outcomes count as processed observations, not predictions scored.
- Material-only alignment = aligned / (aligned + opposed).
- Directional alignment including flat = aligned / (aligned + opposed + flat
  directional predictions).
- Neutral, unobserved and insufficient-data predictions are excluded from the
  directional denominator and reported separately. A zero denominator yields null.
- No synthetic trades, P&L, or execution authorization are created by this report.

Modern UI includes a separate on-demand observation performance panel with
7/30/90 day and pair filters, group counts, coverage and sample sizes.
This is forward-observation diagnostics, not a point-in-time backtest or
calibrated probability estimate. Related news/pairs can be correlated; raw
sample counts must not be interpreted as independent statistical trials.


### Risk alert operator preference (migration 044)

The admin News AI guardrails include a Telegram Market Risk Watch checkbox.
The saved value is disabled by default (including missing/NULL overrides and
reset to defaults). Both the scheduler and the dispatcher require the
environment ceiling, saved opt-in and existing explicit global Telegram
authorization. The dispatcher checks the current value on its own database
session before transport; a preference change cannot recall an already
dispatched message. Unavailable settings fail closed.

Deployment must apply migration 044 before enabling the feature. Verify SELECT
on news_ai_settings for the existing dispatcher account, and normal settings
write privileges for the existing application identity; do not create an
additional production user. Keep the environment ceiling and saved preference
disabled until separately authorized. This does not change trading permissions.


### Manual source evidence review (migration 045)

Administrators can record an attributed assessment of one specific crypto
news report in an immutable risk evaluation. Provide a reference HTTPS URL,
specific claim, excerpt and rationale; choose supports, contradicts or
inconclusive. References are stored as reported text and never fetched by the
server. The reviewer must actually inspect the original source independently.
The system does not authenticate the reference publisher or establish that
the excerpt is accurate.

The admin-only GET/POST /api/news/risk-reviews/{evaluation_id} endpoints
store and list operator attestations, with bounded ID pagination. Event IDs
must occur in the original snapshot; identical submissions by the same
reviewer are idempotent. Subsequent reviews are append-only, not replacements.
The review is tied to the specific claim and is not an automated factual
verification of the whole report. The review ID, reviewer identity and outcome
are recorded in the audit trail.

The Modern UI exposes the review form and history in each crypto evaluation
for administrators only. Reviews do not rewrite old evidence, change model
confidence, set claim_verified, promote strategies, or authorize paper or live
execution. Automated retrieval of vetted primary sources and claim-specific
verification remain outstanding. Apply migration 045 and verify privileges
for the existing application account before rollout.


### Automated primary publication retrieval (migration 046)

The opt-in primary publication collector polls fixed HTTPS RSS endpoints:
Bitcoin Core announcements (software/security/release scope) and Federal
Reserve monetary-policy releases. It does not fetch arbitrary report or model
URLs, follow redirects, or accept oversized feeds/DTD declarations. Polling
defaults off via NEWS_PRIMARY_SOURCES_ENABLED. Validate actual endpoint
reachability, RSS structure and timestamp/host acceptance in staging before
enabling. Each version is stored with its first retrieval timestamp; missing
or unavailable feeds do not refute claims.

The evaluator uses only publications retrieved before its decision context
cutoff, within a bounded seven-day archive query. Exact normalized URL or
title matching within two days of the report identifies a publication
reference, not claim truth. The original publication scope, excerpt and
timestamps are persisted with the evaluation and presented as untrusted
context to the model. Neither a match nor human review sets claim_verified
or authorizes execution. Modern UI shows publication references. No matching
publication does not establish that a story is false. Feed coverage is not
exhaustive; ETF/whale/liquidation facts and automated claim-level entailment
remain outstanding. Retention and application table privileges require
operator approval before rollout.


### Retrospective watch replay diagnostics

Run a bounded read-only replay against persisted watch evaluations and existing
historical closed candles:

    python -m ai.replay_news_risk --as-of 2026-12-03T12:00:00Z --days 7 --limit 100 --symbol BTCUSDT

The cutoff must be timezone-aware and nonfuture. The command reads at most
500 evaluations (oldest-first within a 1–90 day window), reports truncation,
preserves the original stored bias and ATR, and compares replay outcomes with
reaction statuses recorded by the cutoff. Pending windows do not query
future candles. Missing/insufficient outcomes are not counted as scored
directional samples. No database mutations, AI calls, Telegram delivery or
paper/live execution are initiated.

This is a retrospective diagnostic, not a point-in-time backtest or trading
performance claim: historical OHLCV can have been repaired or backfilled
after the decision. Candle ingestion availability is not proven. Stored
predictions are not regenerated and synthetic P&L is not produced.

Primary publication matching selects the latest revision retrieved by the
cutoff for each source and canonical URL before ranking exact reference and
title matches. A later correction supersedes an older title match only after
it has been retrieved. Matching remains reference evidence, not automatic
claim verification.


### Existing macro overlay paper-entry safety

The News AI executor must use exactly one active, unarchived, non-ML
`news_ai_overlay` paper deployment for the requested symbol/market/timeframe.
It no longer creates an overlay implicitly or inherits another strategy's
capital/risk settings. Paused, archived, missing or ambiguous deployments
block entry. Position config IDs and optional Telegram alerts come from that
deployment; risk watch digest controls are independent.

Macro immediate-entry candidates must have a post-schedule model decision.
The first UTC-grid candle strictly after that decision is the only simulated
entry window (intraday/day timeframes). Pending decisions may release the
claim and retry before the window expires. The current forming candle must
immediately follow the latest closed signal candle; its opening price plus
configured slippage is used for the simulation, not the previous close.
Entry delay is capped by the existing paper engine limit. Stops and targets
are rebased from the simulated fill. This may reduce entries significantly,
especially for slow timeframes or missing forming-candle data.

The shared paper engine advisory lock serializes the fill with normal paper
workers. The overlay deployment and signal row are rechecked under transaction
locks; the position insert and signal disposition commit together. Daily cap,
circuit breakers, confluence, exposure and same-config closed-trade duplication
checks remain applicable. Regression tests exercise disable, rollback,
timestamp, deployment identity and alert preference behavior.

This hardens the preexisting macro paper path only. A macro calendar actual
is still provider-reported, not independently verified. Crypto risk watches
and wait-for-reaction signals remain blocked from execution; publication
reference matches, manual attestations and diagnostic reaction alignment do
not authorize trades. No real-money orders are supported by this change.


### Exchange-reported liquidation observations (migration 047)

Optional observer: `NEWS_BYBIT_LIQUIDATIONS_ENABLED=1` (default off).
Uses the public linear WebSocket on the documented Bybit mainnet endpoint;
no API key, account actions, orders, or fallback to bypass access restrictions.
Initial allowlist BTCUSDT and ETHUSDT. Protocol reference:
https://bybit-exchange.github.io/docs/v5/websocket/public/all-liquidation
and https://bybit-exchange.github.io/docs/v5/ws/connect.

The exchange reports liquidated position side, executed size and bankruptcy
price; Buy means liquidated long and Sell means liquidated short. Price is
not the actual execution price. Size multiplied by bankruptcy price is
explicitly a USDT valuation proxy, not realized loss or executed notional.
Migration 047 stores timestamped observations separately from the deprecated
Binance liquidation table and estimated heatmaps. Exact frame retransmissions
are idempotent; identical items inside a frame are preserved. No unique
exchange event ID is supplied, so deduplication across distinct frames
cannot be guaranteed.

The bounded 1h sample includes only records received by the closed-candle
cutoff, up to 500 rows. Overflow, empty data and invalid evidence are reported
as unknown, never extrapolated. Stream reconnects, incomplete subscriptions
or ingestion delays may create gaps; coverage and global liquidation totals
remain unknown even if individual observations are present. News AI prompt,
snapshot, Modern UI and risk digest distinguish exchange-reported observations
from inferred liquidation or causal claims. No change to execution policy.

Before activation: apply migration on staging, verify existing account grants,
test documented endpoint from CMS without bypassing restrictions, confirm
subscription acknowledgement and application ping/pong, compare real received
messages with stored side/size/price/timestamp values, exercise pause and
reconnect, and establish retention and disk budget. Keep disabled if access,
data quality, or reconciliation is not demonstrated. No new systemd unit or
database identity is needed for the News AI supervisor.


### Reported US spot ETF flows (migration 048)

Optional collector: NEWS_ETF_FLOWS_ENABLED=1 and SOSO_API_KEY in the server
environment (both required, disabled by default). Never place credentials in
source, frontend, URLs or logs. Fixed HTTPS SoSoValue v1 summary-history
endpoint; BTC and ETH, country_code=US, last 10 observations, hourly polling.
See https://sosovalue.com/developer/docs/reference/etf-summary-history and
https://sosovalue.com/developer/docs/guide for the provider contract and quota.
No redirects or immediate retries; API entitlement and actual response shape
must be confirmed in staging before enabling.

Migration 048 archives each received batch and preserves revisions, including
null observations. The query selects the latest batch at or before the
closed-candle cutoff, never a later revision. Same-day US observations are
treated as unknown until the next New York calendar day. A previous reported
trading day's signed USD net flow is shown with its date and retrieval time;
newer unknown days remain explicit. Older-than-three-hour polls and
older-than-five-calendar-day flows are suppressed. These initial freshness
bounds are conservative, not a US exchange holiday calendar or settlement
guarantee. No missing value is filled from AUM, holdings, trading volume or
price changes. Zero is retained only when reported as zero.

ETF data are provider-reported, not independently verified; outflows do not
prove direct spot sales or news causation. Only BTC/ETH target symbols receive
their corresponding asset evidence. Prompt, immutable snapshots, Modern UI
and Telegram digest expose the reported value and limitations. No paper/live
execution authorization changes. Verify provider usage rights, key access,
quota/backoff, live response reconciliation and data retention before rollout.


### Provider-labelled whale transfer observations (migration 049)

The existing wallet tracker collects swap activity, not comprehensive
exchange deposits and withdrawals. This optional read-only collector uses
the Whale Alert Alerts API with structured transaction attribution:
https://developer.whale-alert.io/api-account/documentation

Enable only after staging acceptance with NEWS_WHALE_ALERT_ENABLED=1 and
WHALE_ALERT_API_KEY in the server environment. The provider requires an API
key in the WebSocket query; the client refuses redirects and suppresses
transport logs and exception details. No credentials are stored in the
database or exposed in the UI. Subscription access and actual response
schema must be verified before enabling.

Initial subscription: Bitcoin native BTC and Ethereum native ETH transfer
alerts of at least USD 1 million. The parser requires the acknowledged
channel, matching timestamps, a valid transaction hash and one matching
native-asset transfer. Ambiguous multi-asset/subtransaction alerts are
excluded. Classifications are to_labelled_exchange, from_labelled_exchange,
same_exchange, exchange_to_exchange, ambiguous and unclassified. Mixed
ownership legs remain ambiguous; an unclassified address is not proof of
non-exchange ownership. Provider-reported alert value is not necessarily
the amount deposited into or withdrawn from an exchange. No parsing of
free-form alert text as attribution.

The first observation per chain/transaction hash/asset is immutable.
Provider label or value revisions are not retrospectively applied. Native
quantity is recorded to 18 decimal places; provider USD value is rounded
to cents, not independently reconciled spot execution value. One-hour
samples are limited to 500 observations known by the closed-candle cutoff.
Empty, invalid, unsupported or overflowing samples remain unknown. Exchange
net flow is deliberately null; no completeness, causation or trade
authorization is inferred. The prompt, risk snapshot, Modern UI and
Telegram digest expose this limited evidence. The current implementation
does not attempt full blockchain balance or exchange-flow accounting.

Before rollout: verify provider entitlement and terms, actual endpoint
reachability, acknowledgement and structured labels, compare alerts with
stored hash/quantity/value/timestamps, exercise reconnect/pause, verify
existing database permissions, set retention and review sample coverage.
No new database user, systemd service or paid subscription is required by
the code change itself; provider access may require a subscription.


### Deterministic evidence fusion and reaction research eligibility

Version `news_evidence_fusion_v1` records the separate market, publication,
funding/OI, ETF, liquidation and whale observations in the frozen evaluation.
It derives price shock (>=2 ATR), unusual volume (>=3 times prior median),
price direction and OI direction from numeric evidence. ETF net flow is a
provider-reported sign on its own trading date; liquidation sides and whale
transfer categories indicate only that some observations exist. The clocks,
scopes and limitations of each source remain distinct in the raw snapshot.
No weighted score, probability, independent-source vote or causal attribution
is inferred. Repeated exact primary publication IDs count once and still
do not establish factual claim verification.

The reaction worker records research eligibility alongside its existing
terminal result. An aligned research candidate requires this versioned
initial assessment, valid price and volume context, a directional model
output meeting the frozen confidence threshold, an aligned >=1 ATR move
over the three contiguous post-evaluation candles, and a timely observation.
The timing window starts at the existing reaction due time and ends 120
seconds later. This is an initial, uncalibrated research sampling policy,
not a profitable-entry rule. Late, incomplete or legacy evidence remains
ineligible and the rejection reasons are retained. An aligned candidate
does not certify point-in-time ingestion of historical candle data, verify
the claim, authorize a paper fill or change live trading permissions.
There is no migration: the existing evaluation and reaction JSON fields
carry the additional versioned metadata. The Modern UI and risk digest
present these assessments, not new trade signals.

Validate prospective coverage and candidate selection, then compare
cost-aware research backtests using a subsequent execution candle, with
fees, slippage, and conservative same-bar exit handling. Do not report
reaction alignment as trading win rate or realized P&L. All crypto watches
and wait-for-reaction execution paths remain blocked.


### Cost-aware confirmation research backtest

Read-only CLI (run against an approved research/test database first):

```bash
python -m ai.backtest_news_confirmation \
  --symbol BTCUSDT --market futures --timeframe 15m \
  --as-of 2026-12-04T04:00:00Z --days 7 --limit 500
```

Only previously persisted aligned research candidates are considered, with
their original evaluation, reaction, observation timestamp and frozen
confidence threshold rechecked. Legacy watches are not retroactively
promoted. Entry is at the first UTC-grid candle strictly after the recorded
observation. Initial research assumptions: 5,000 quote units starting
equity, 1% modeled stop risk, 2 ATR stop, 2R target, maximum 12 holding
bars, existing backtest fee/slippage configuration. All are explicit CLI
parameters, not optimized or validated live strategy settings. Size is
capped at unlevered equity including entry fee; spot shorts are excluded.
One pair/market/timeframe per run with no overlapping positions or reentry
on the exit bar. Shared accounting handles adverse slippage, both fees,
gap exits and stop-first dual touches. Futures use recorded settled funding
events only; coverage is unknown and missing settlements may bias P&L.
No intrabar liquidation/margin model or mark-to-market equity curve.

A missing/invalid candle or incomplete trade halts further compounding.
Never force an exit just because the requested cutoff has been reached.
Output includes bounded sample/disposition counts, per-trade entry/exit,
fees, observed funding, net P&L after recorded costs, closed-trade equity,
win rate, profit factor and closed-trade drawdown. Undefined metrics are
null, including profit factor with no losses. Truncation and incomplete
trades are explicit; these are partial results, not a full portfolio
backtest. Current historical OHLCV cannot establish whether candles were
available at the original decision time. No synthetic confirmation,
database writes, Telegram sends, paper positions or execution authorization.
This CLI is not a production acceptance run: require actual frozen
prospective candidates, source reconciliation, walk-forward/held-out
testing and funding coverage review before assessing profitability.


### Modern UI confirmation research

Open **News AI → News confirmation research backtest** in Modern UI.
Admin/trader users can run an explicit simulation through
`POST /api/news/confirmation-backtest`; viewers cannot launch computation.
The CLI and API share the validated backtest service. The web request is
limited to 30 days, 100 evaluations and 100 holding bars per candidate.
Existing authenticated compute rate limiting and a nonblocking per-process
single-run semaphore protect the web process. The semaphore is not a
distributed job queue; multiple web processes have independent slots.
Invalid requests return 422, busy requests 429, and unavailable research
data/backend failures 503. Compute rate-limit bookkeeping may write its
existing control table; the research service itself reads market/evaluation
data and never writes strategy, signal, trade or Telegram records.

The form accepts an explicit offset-aware cutoff (blank selects approximately
now), scope, equity, risk, ATR stop, target R, holding bars and optional fee
and slippage decimal rates; blank cost rates use server backtest defaults.
The result separates simulated trade P&L from realized paper P&L, includes
dispositions and applied settings, and shows missing/partial results without
inventing values. A browser-session comparison baseline pins the cutoff
for a second parameter run and displays both results/settings. It is not a
persisted run catalog or a multi-strategy portfolio comparison; equal scope
and cutoff do not guarantee that historical source data have not changed.
No auto-run, paper promotion, external provider call or execution authorization.

CI coverage includes role enforcement, invalid inputs, busy/rate-limit
responses, error redaction, shared cutoff arithmetic, UI result validation,
comparison and a real-backend empty-data browser smoke test. Actual
candidate-bearing data, load testing on CMS and held-out strategy performance
are still required for acceptance.


### Permanent confirmation research history (migration 050)

A deliberately separate archive, `news_confirmation_research_runs`, stores
server-generated research reports with strategy identity
`news_ai_confirmation_research_v1`. Do not import these IDs into
`backtest_runs`, the executable strategy registry or Master Strategy
promotion gates. The existing promotion contract expects a different
simulation/data-segment provenance and must not treat these diagnostic
results as validated holdout evidence. Reports explicitly carry
`promotion_eligible=false` and `execution_authorized=false`.

The run form has an unchecked-by-default "Save result to research history"
control. The existing admin/trader POST request accepts only parameters and
the boolean save_result; clients cannot submit a fabricated report.
The server runs the research service, saves its canonical JSON with SHA-256
content key, and audits the saved run ID/hash using the existing best-effort
route audit helper. Exact reports deduplicate, preserving the first saver
and timestamp. Hashes detect content mismatch, not tampering by a privileged
database writer able to replace both payload and hash. Report size is
bounded to 512 KiB. Save failures return an error rather than claiming
persistence. Compute-only runs remain unsaved. Audit logging follows the
existing best-effort policy and is not atomic with the report insert.

Authenticated GET /api/news/confirmation-history and
GET /api/news/confirmation-history/{run_id} provide paginated summaries
and integrity-checked full reports. Viewers may read, not run/save.
Modern UI supports explicit history loading and archived comparison
baselines. Each report includes applied settings, cutoff, evaluation
limit, sampled evaluation IDs and candidate IDs, trade details and
dispositions. These are result archives, not full market-data snapshots;
historical candle revisions can change a rerun. No automatic promotion,
paper positions or Telegram delivery. No new DB user is needed. Before
deployment verify migration/grants, archive retention and a backup/restore
round trip. Cross-strategy comparison and Master Strategy eligibility
require a separate compatible evidence contract and held-out validation.


### Master Strategy catalog integration (research-only)

The existing GET /api/backtest/strategies response now includes a separate
event_strategies catalog alongside the executable strategies list. Strategy
Library shows News AI Overlay (news_ai_overlay) and News AI Confirmation
Research (news_ai_confirmation_research_v1), with navigation to the
existing News AI research view and, for the overlay only, the existing
Paper Trading controls. The overlay retains its original per-pair
paper_configs, activation/report/Telegram preferences and execution rules.
These links do not create or activate a deployment. The confirmation
research identity is not a generic candle-rule runner or promotion target.
No change to existing macro execution eligibility or crypto watch gates.

The identities and conventional inverse aliases are reserved against
custom strategy creation, updates, legacy imports and worker registry
shadowing. Research config creation and activation are rejected in
the paper engine, including batch activation and direct activation by ID;
entry evaluation skips a research config even if one already exists.
No cleanup of existing rows is automatic. Before migration/rollout inspect
custom strategy definitions and paper configurations for identity collisions
and resolve them explicitly if present. Existing overlay name and rows
remain unchanged. No additional migration or system service.

Catalog integration does not implement a validated holdout contract,
cross-strategy comparable returns, a new confirmation execution adapter
or automatic promotion. Next acceptance requires prospective verified
evidence, real candidate-bearing data, holdout results and explicit
owner review before paper activation.


### Scoped automated attribution and promotion readiness review

`news_publication_attribution_v1` verifies only that the same HTTPS URL
and exact headline (whitespace normalized, punctuation/numbers/case
preserved) appear in a previously retrieved, allowlisted official
publication snapshot. The source, scope, host and published/retrieved
timestamps must be consistent with the evaluation cutoff. A same-URL
different headline is a metadata mismatch, not evidence that a news claim
is false. Title-only, untrusted origin, or future retrieval is unverified.
Multiple inconsistent matching headlines produce a metadata conflict.
This is not arbitrary natural-language factual verification, independent
corroboration, proof of causal impact, or a new execution gate. Primary
feed reachability and actual source reconciliation remain prerequisites.

Operator reviews are additionally summarized by exact claim text and
event ID. Opposing attestations are never resolved by majority vote; claims
from different events or differing text remain separate. The all-review
assessment scans at most 201 records independently of pagination and
returns review_limit_exceeded if there are more than 200. It is a current
review summary, not historical evidence as of the original evaluation.
Both attribution and review assessments are visible in News AI history.

The authenticated read-only GET /api/news/confirmation-promotion-review
takes two distinct integrity-checked archived research IDs. Checks include
matching scope/settings, chronologically disjoint windows and evaluation
IDs, complete samples, configured minimum test trades and profit factor
from the existing promotion policy, and positive net P&L after recorded
costs. A later retrospective window does not establish untouched holdout
status. The diagnostic is always blocked until a prospective locked
validation contract, verified relevant claims, original market-data
availability, comparable R-multiple metrics/rank criteria and an approved
execution adapter exist. Futures funding coverage is an additional
blocker. No policy changes, promotion, order, trade, alert or new migration.
The Modern UI review form shows each check and mandatory blocker.


### Prospective confirmation validation (migration 051)

Open News AI → Prospective confirmation validation. First save a complete
development research run containing closed trades. An admin/trader may
register a single immutable plan for that archive. The server reads the
integrity-checked development report and current shared minimum trade/PF
thresholds; the request supplies only the development ID and 7–30 days.
Registration uses the MariaDB UTC clock and starts at the next UTC
midnight. A unique development_run_id and FK preserve the binding. Repeated
registration of the same duration returns the same plan; a different
duration conflicts. There is no edit, delete, or cancel route.

The protocol locks exact scope, all explicit cost/risk/exit settings,
window, 100-evaluation bound, policy thresholds, selected research
source-file SHA-256 and canonical protocol hash. If the configured
minimum trade count exceeds 100, registration fails rather than silently
lowering the shared policy. After the window ends, an admin/trader may
explicitly finalize. The server recomputes against the locked cutoff and
settings only; early requests or changed source-file fingerprint fail.
The first successfully saved result wins using a conditional update,
including concurrent finalization attempts; retries return that result.
The archive stores the diagnostic report and its hash, not a promotable
backtest_runs record. Audit uses the existing best-effort route helper.
Viewers can look up a known plan ID; no mutation access.

POST /api/news/confirmation-validation registers a plan.
GET /api/news/confirmation-validation/{plan_id} reads it.
POST /api/news/confirmation-validation/{plan_id}/finalize finalizes it
under existing compute limits and the shared per-process research slot.
The result checks sample completeness, minimum closed trades, minimum PF
and positive net P&L after recorded costs. Empty/truncated/incomplete
samples do not become performance acceptance.

This pre-registration does not make a dataset inaccessible: ordinary
research can still inspect market data, and other development archives
can register plans. It does not prove an untouched holdout or freeze
collectors, model versions, dependencies, mutable historical candle
data, source availability, or original funding coverage. The selected
source-file fingerprint assumes deployment restarts the running web
process; it is not a signed build attestation. A changed implementation
requires a new development archive/plan; no forced result rewrite.
Even diagnostic_pass retains promotion_eligible=false and
execution_authorized=false. No scheduling, live paper entry, Telegram
delivery or production migration is performed by registration alone.
Before rollout validate migration/FK, permissions, retention and
candidate-bearing staging runs; require prospective data provenance
and a compatible risk/return/promotion contract separately.


### Market input receipts and reconciliation

New evaluations preserve up to 21 most recent closed candles from the
actual feature dataframe used for initial price/volume measurements.
New reactions preserve the three open/close inputs used in the reaction
calculation. Read completion time, scope, closed-candle values and
canonical SHA-256 are recorded in existing JSON fields. Missing, invalid,
gapped, future or off-grid inputs do not produce a valid receipt.
The reaction observation timestamp uses the completed read rather than
the start of the worker polling cycle. Settled funding context additionally
records the selected mark price and read time. The evaluation's recorded
ATR is still the feature value used; this is not a full feature lineage
or recomputation archive.

Authenticated GET /api/news/risk-reconciliation/{evaluation_id} compares
these recorded inputs against current scoped database rows. Open the risk
history evaluation and select Compare recorded market data in Modern UI.
Revised fields and missing candles are identified without rewriting the
original receipt. Legacy evaluations remain receipt_unavailable. Funding
is compared only for the recorded settlement event and does not establish
coverage. Comparisons are at the normalized floating-point representation
used by the research calculation, not exact exchange decimal reconciliation.

A recorded read is application-level evidence, not independently verified
exchange data, original collector receipt timestamp, ingestion latency,
or proof that a historic candle existed at its close. No historical
timestamps are inferred or backfilled. No global collector/upsert changes,
new schema, or trade authorization. Quote volume, individual fills,
full OI lineage, exchange-level reconciliation and prospective source
ingestion provenance remain outstanding. The validation fingerprint now
includes the receipt implementation and evaluation/reaction workers.


### Free-first Hyperliquid wallet capture (migration 052)

Public API reference: https://hyperliquid.gitbook.io/hyperliquid-docs/for-developers/api/info-endpoint
and https://hyperliquid.gitbook.io/hyperliquid-docs/for-developers/api/rate-limits-and-user-limits.

The initial adapter uses only the fixed public /info endpoint, without API
keys, signing or exchange calls. Explicit single-wallet test capture:

```bash
HYPERLIQUID_WALLET_CAPTURE_ENABLED=1 python -m wallet_tracker.capture_hyperliquid --wallet <public-address>
```

The command requires the existing signal_bot_test database. Apply migration
052 to the approved test environment before running it. It requests a
rolling 24-hour fill window and a main perpetual DEX position snapshot.
Native USDC-denominated perpetual fills are archived separately from
GeckoTerminal/Birdeye spot swaps. Spot and builder DEX rows are excluded.
Signed start position and quantity determine open/increase/reduce/close/flip.
The first-seen fill identity is wallet plus trade ID; differing payloads
for that identity fail the transaction. Provider decimal amounts are
retained as strings. Position values and unrealized P&L are provider
reported, not independent valuations.

A 2,000-fill response cap is explicit; history completeness is always
unknown. No claim of complete wallet profitability, equity, ROI, win
rate or funding P&L. This tool is not a scheduled collector; do not
loop it without IP-wide weighted pacing and cooldown. No automatic
wallet discovery, WebSocket subscription, paid subscription, production
write, Telegram delivery or paper entry. Next: isolated DB and live
public endpoint acceptance, bounded incremental polling with coverage
gaps and retention, funding/ledger reconciliation, authenticated UI and
per-wallet alert controls. Keep paid providers optional.


### Incremental Hyperliquid monitoring (migration 053)

After migrations 052–053 on an approved isolated signal_bot_test database,
run one cycle explicitly, or add --loop for repeated polling:

```bash
HYPERLIQUID_WALLET_CAPTURE_ENABLED=1 python -m wallet_tracker.monitor_hyperliquid \
  --wallet <public-address> --wallet <another-public-address>
```

Select one to five distinct wallets. Use --loop only in a controlled test
environment. The first request covers up to 24 hours. Subsequent requests
start at the previous successful requested end minus five minutes; a
capped response instead retries from its previous requested start minus
the overlap, bounded by the same 24-hour lookback. A gap beyond that
lookback is stored in prior_gap_ms; previous_capped and response_cap_reached
are separate flags. These are observed request intervals, not guaranteed
exchange history coverage. A busy account may remain capped despite retry;
there is no claim of pagination completeness or automatic gap repair.

A shared per-process rolling 60-second local weight budget of 600 reserves
120 for each userFillsByTime request (worst-case 2,000 rows), and 2 for
clearinghouseState, before sending, including unsuccessful requests.
Hyperliquid's documented per-IP budget is 1,200 weight/minute. Other
clients sharing the IP are outside this limiter. On HTTP 429 the cycle
stops, respecting Retry-After seconds or HTTP date and a minimum 60-second
cooldown before the next request. In-memory cooldown does not survive
process restart. Loop interval is five minutes after each cycle.
Reference: https://hyperliquid.gitbook.io/hyperliquid-docs/for-developers/api/rate-limits-and-user-limits

The runner checks the existing wallet_tracker pause control and takes a
test-monitor MariaDB advisory lock. It persists through the same
lock-owning session after rechecking ownership. Existing standalone
capture command is a separate operator tool; do not run it concurrently.
No changes to the DEX worker or its production service. The test heartbeat
is hyperliquid_wallet_test. Successful fills are first-seen, duplicates
are idempotent and differing duplicate payloads roll back the batch.
Provider responses and connectivity still require actual acceptance.
Wallet discovery, adaptive interval subdivision, wallet funding/ledger
reconciliation, rank metrics, UI tracking controls, and alert delivery
remain separate work. No paid key, real order, Telegram or automatic
production activation.


### Hyperliquid public wallet discovery and observed performance

Explicit bounded discovery uses the native public WebSocket trade feed,
not an account credential or a paid indexer:

```bash
HYPERLIQUID_WALLET_CAPTURE_ENABLED=1 python -m wallet_tracker.research_hyperliquid discover \
  --coin BTC --seconds 30 --min-notional 10000 --limit 20
```

Supported sample coins are BTC, ETH and SOL. Each invocation opens one
public subscription, checks its acknowledgement, records at most 2,000
trades for 5–45 seconds and reports up to 50 participant addresses.
Deduplication uses (event time, coin, trade ID) as specified in the public
trade schema. Both buyer and seller are counted once per trade, including
same-address transactions; notional is not capital, profit, or a position
direction. Candidates are sorted by observed activity only. Discovery
prints a transient sample and does not persist the discovery results or
auto-enroll wallets. There is no continuous discovery daemon in this
phase. Select public candidate addresses explicitly for the existing
isolated monitor. Do not identify real people or infer common ownership
from the addresses.

After approved test capture, review observed fill performance:

```bash
python -m wallet_tracker.research_hyperliquid performance \
  --wallet <public-address> --coin BTC --days 7
```

Requires signal_bot_test; omit coin for all observed main-perp assets.
The bounded archive query excludes fills received after the as-of cutoff,
checks row/payload identity and checksum, and returns a sample-limit status
rather than summing a silently truncated sample above 10,000 fills.
Decimal arithmetic preserves reported closedPnl, reported fees and
observed notional by wallet and coin. Closing/reducing fills are not
complete round-trip trades. Provider documentation describes frontend
closed PnL and separately exposes API fee, but the accounting semantics
have not been independently reconciled on live fills; subtracting fees
unconditionally could double count them. Keep these reported totals
separate. Fee-adjusted net PnL, funding, ROI, trade win rate, profit
factor and drawdown stay unknown. No profitability ranking eligibility,
execution or Telegram authorization. No migration or production changes
in this phase.

Official references:
https://hyperliquid.gitbook.io/hyperliquid-docs/for-developers/api/websocket/subscriptions
https://hyperliquid.gitbook.io/hyperliquid-docs/trading/entry-price-and-pnl

Next validate public WebSocket schema/connectivity on CMS staging,
reconcile API closedPnl/fee with position lifecycle and actual funding
and ledger records, then add durable discovery history, tracked-wallet
controls and an explicitly coverage-aware performance dashboard.


### Hyperliquid funding and position lifecycle diagnostics (migration 054)

Run only against the approved isolated signal_bot_test environment:

```bash
HYPERLIQUID_WALLET_CAPTURE_ENABLED=1 python -m wallet_tracker.research_hyperliquid ledger --wallet <public-address>
```

This explicit one-shot command shares the monitor advisory lock, respects
the wallet_tracker pause control, and requests userFunding and
userNonFundingLedgerUpdates for the same last 24-hour interval. Each
response has a 2,000-row application bound and conservative local request
weight reservation of 120. The first provider error aborts the command;
there is no automatic retry or recurring ledger polling. Migration 054
archives both responses in one content-addressed receipt with observed
timestamps, scope, caps and summary. Overlapping receipts are not summed.
Funding totals are provider-reported signed USDC by native perp coin;
ambiguous repeated (time, hash, coin) identities suppress the totals.
Nonfunding deltas are retained with their reported type, not converted to
profit or signed cash flows. Unified account/spot/builder DEX balance
attribution is not established. Empty funding is unknown, not proof of
zero cost. No funding completeness or net cash-flow certification.

The existing performance command also reconstructs observed flat-to-flat
episodes with weighted-average entry using exact rational arithmetic.
It compares reconstructed gross, modeled gross minus reported fees
(including rebates), and the provider closedPnl sum within an explicit
0.00001 USDC diagnostic tolerance. Output rounded to 8 decimal places.
Starting-open and ending-open episodes and flips are not treated as
completed episodes. Any ambiguous same-millisecond order or discontinuity
disqualifies that coin from episode diagnostics. This does not prove
history completeness; even a coherent chain can omit a flat-to-flat
round trip. No funding allocation to episodes, ROI, certified net PnL,
win rate, profit factor, or rank eligibility. The provider API example
and frontend PnL definition do not establish identical field semantics;
actual live fill/ledger reconciliation remains required.

Official references:
https://hyperliquid.gitbook.io/hyperliquid-docs/for-developers/api/info-endpoint/perpetuals
https://hyperliquid.gitbook.io/hyperliquid-docs/trading/entry-price-and-pnl
https://hyperliquid.gitbook.io/hyperliquid-docs/for-developers/api/rate-limits-and-user-limits

No production deployment, paid provider requirement, trading, or alerts.


### Hyperliquid Wallet Tracking workspace (migration 055)

Modern UI → Wallet Tracking → Hyperliquid wallet research. Explicitly
load the selection and enter up to five public wallet addresses. The
singleton selection uses optimistic revision checks and transactional
updates; concurrent stale edits receive HTTP 409. Viewer access is
read-only, and admin/trader edits require the existing signal_bot_test
database. The selection is separate from DEX spot tracked_wallets and
does not enable Telegram, start a service or authorize execution.

After applying migrations in the approved test environment, the operator
may explicitly run the existing monitor using the saved selection:

```bash
HYPERLIQUID_WALLET_CAPTURE_ENABLED=1 python -m wallet_tracker.monitor_hyperliquid --selected --loop
```

The selected-mode worker reloads the list each cycle and checks its
revision before requests and persistence, as well as the existing wallet
pause control and advisory lock. An empty selection skips polling. Changes
take effect on subsequent cycles; an already in-flight HTTP request or a
write racing a change cannot be atomically revoked. Explicit --wallet
mode remains separate. No production service is enabled by this feature.

Authenticated GET /api/wallets/hyperliquid/selection reads the configuration.
Audited PUT updates it with wallet list and expected revision.
GET /api/wallets/hyperliquid/dashboard reads a single public address,
optional coin and 1–30 days from the local archive; no provider call.
It reports observed reported closed PnL/fees, per-coin sums, request
cap/gap counts, latest position snapshot and freshness, plus bounded
episode diagnostics (up to 100 displayed episodes). No verified net
PnL/ROI/ranking or live service status is inferred. The latest position
snapshot is account-wide, not filtered by the performance coin. Discovery
remains an explicit CLI sample; no durable discovery catalog, WebSocket
wallet watch, ledger display, provider reconciliation, alert or production
acceptance is included in this increment.


### Durable discovery and observed leaderboard (migration 056)

After migrations through 056 on an approved isolated signal_bot_test
database, explicitly capture and archive a public discovery sample:

```bash
HYPERLIQUID_WALLET_CAPTURE_ENABLED=1 python -m wallet_tracker.discover_hyperliquid --coin BTC --seconds 30 --min-notional 10000
```

Optional --loop captures the selected asset at five-minute intervals after
each completed attempt. The test discovery runner shares the existing
Hyperliquid test advisory lock with selected-wallet monitor and ledger
capture; these cannot run simultaneously. It checks the pause control
before sampling and before saving. Stop the discovery runner before
starting the monitor. No automatic service start, enrollment, or production
writes. The earlier transient discovery CLI remains available separately.

Migration 056 archives each bounded trade sample and reproducible summary
using a canonical SHA-256 receipt. Identical receipts are idempotent.
GET /api/wallets/hyperliquid/leaderboard reads the most recent archived
sample for BTC/ETH/SOL and the selected-wallet observed closed PnL for
a common cutoff, asset and 1–30 day period with minimum observed fill
filter. It uses the existing as-of archive checks and exact-decimal sorting.
No summation of overlapping discovery samples, no claim of complete
history or population-wide profitability. Excluded wallets have explicit
reasons. Discovery interval is independent of the PnL period filter.
A sample's original timestamps and cap/truncation markers are displayed.

Modern Wallet Tracking → Hyperliquid wallet research → Wallet activity
and observed P&L leaderboard. Load explicitly, inspect a wallet, or add
a candidate to the existing selection draft after loading the selection
as an authorized trader/admin on the isolated test environment. Saving
the draft remains an explicit versioned action. The leaderboard never
calls an external provider. Observed PnL compares at most the five
selected wallets; unknown and insufficient samples are not zero-ranked.
Fees remain separate, verified net PnL/ROI/trade win rate and execution
eligibility remain unavailable. There is no Telegram integration in this
increment. Discovery and wallet history retention, durable shared provider
pacing, actual endpoint schema and production acceptance remain open.

### Unified Hyperliquid collector on the isolated test database

Apply migrations through 056 on the approved `signal_bot_test` database and
save the wallet selection in Wallet Tracking. Start the collector in the
foreground with the existing Hyperliquid capture opt-in.

```bash
MYSQL_DATABASE=signal_bot_test HYPERLIQUID_WALLET_CAPTURE_ENABLED=1 python -m wallet_tracker.collect_hyperliquid
```

The unified runner holds one advisory lock for sequential BTC, ETH, and SOL
discovery samples, selected-wallet REST reconciliation and the selected-wallet
WebSocket. Stop any standalone Hyperliquid writer before starting it. Use
repeatable `--coin` to select discovery assets. Discovery continues with an
empty wallet selection. A discovered address becomes eligible for monitoring
after an operator explicitly saves it in the selection.

The WebSocket subscribes to unaggregated public `userFills` for the saved
addresses. Recent snapshots and updates share the REST fill identity and
archive. Snapshot replay preserves the original first-seen fill and never
advances the REST window. After a disconnect the stream resubscribes with
backoff while REST runs independently. REST reconciles bounded fill windows
and native-perp position snapshots on a five-minute cycle. It also collects
matching funding and non-funding ledger windows, with a 15-minute wait
after each successful ledger receipt. Both REST paths share one local
weighted budget and respect provider cooldowns. Position and ledger
snapshots update on the REST cadence.

The runner rechecks selection and pause state before subscribing and
guards archive commits with the lock, current pause state, and the saved
revision. Check `hyperliquid_discovery_test`, `hyperliquid_wallet_test`, and
`hyperliquid_wallet_stream_test` in `collector_heartbeat` for runtime
status. The Wallet Tracking leaderboard uses archived observations.
The remaining acceptance work includes reconciliation against live data on
CMS, retention, shared IP-wide pacing, verified profitability, and Telegram
and News AI integration.
