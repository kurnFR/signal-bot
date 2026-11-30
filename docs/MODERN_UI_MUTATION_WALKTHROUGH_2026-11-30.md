# Modern UI Mutation Walkthrough (WO-11)

**Date:** 2026-11-30
**Baseline:** `master` (`978e102`)
**Environment:** Isolated staging FastAPI server (`frontend.e2e.fixture_app:app` on `127.0.0.1:18050`) backed by a disposable MariaDB instance (`127.0.0.1:13306`, database `signal_bot_test`), driven via headless Chromium (`frontend/e2e/wo11_walkthrough.mjs`). Production database (`crypto_signals`) and `.env` were not modified.

## Summary

- **Total controls exercised:** 59
- **UI visibility & result:** 57 PASS / 2 FAIL
- **Audit log (`audit_logs`):** 43 PASS / 16 FAIL
- **Both UI + Audit PASS:** 43 / 59

## Findings

1. **Real UI Bug — Telegram `Save to Database` fails with HTTP 422 (`frontend/src/SettingsPanel.tsx:300`)**:
   - `handleSaveTelegramConfig` calls `apiRequest("/api/telegram/config", { method: "PUT", body: JSON.stringify(...) })` without `Content-Type: application/json` (instead of using `json: { ... }`), so FastAPI rejects the body with `422`: `Input should be a valid dictionary or object to extract fields from`.
   - Because no token can be persisted, `Review Telegram test` remains disabled.
   - *Adjacent finding:* `frontend/src/components/OnboardingWizard.tsx` (lines 39, 55, 64, 79) has the exact same `apiRequest(..., { body: JSON.stringify(...) })` bug.
   - Evidence: local failure screenshots written to `.gitignore`d `docs/screenshots/wo11/telegram-save-config.png` and `docs/screenshots/wo11/telegram-test-ping.png`.
2. **Missing Audit Logging on 4 Domains (14 controls + 2 Telegram):**
   - **Services -> Screener (`Pause Screener` / `Resume Screener`)**: routes through `POST /api/research/screener/control` instead of `PUT /api/settings/services/{service}`, so unlike the other 6 services (`SERVICE_PAUSED` / `SERVICE_ENABLED`), toggling Screener writes no `audit_logs` row.
   - **Screener (`POST /api/research/screener/control`)**: saving overrides, resetting overrides, and enabling/disabling scanning are visible in UI but write no `audit_logs` row.
   - **Wallet Tracking (`web/routes/wallet_routes.py`)**: tracking, label editing, Telegram alert toggle, settings updates, and untracking are visible in UI but write no `audit_logs` row.
   - **Master Data (`POST /api/master-data/backfill`, `POST /api/master-data/build-features`)**: job launch controls are visible in UI but write no `audit_logs` row (whereas cancel and dataset delete DO write `MASTER_DATA_JOB_CANCEL_REQUESTED` and `MASTER_DATA_DELETED`).
   - **Telegram (`POST /api/telegram/test`)**: no `log_audit` call on test ping (while `PUT /api/telegram/config` does log `TELEGRAM_CONFIG_UPDATED` when reached).

## Per-Control Checklist

| # | Domain | Control | UI Result | Audit Result | Audit Action(s) | Observed Note | Failure Screenshot |
|---|---|---|---|---|---|---|---|
| 1 | Paper Configs | Deploy tested strategy (Backtest Studio -> Paper) | **PASS** | **PASS** | `PAPER_STRATEGY_DEPLOYED` | E2EPAPERUSDT deployed and shown as Active | — |
| 2 | Paper Configs | Pause active paper config | **PASS** | **PASS** | `PAPER_CONFIG_UPDATED` | Row status changed to Paused | — |
| 3 | Paper Configs | Activate paused paper config | **PASS** | **PASS** | `PAPER_CONFIG_UPDATED` | Row status changed to Active | — |
| 4 | Paper Configs | Toggle Telegram preference (Off -> On) | **PASS** | **PASS** | `PAPER_CONFIG_UPDATED` | Button updated to Telegram On | — |
| 5 | Paper Configs | Toggle Report preference (On -> Off) | **PASS** | **PASS** | `PAPER_CONFIG_UPDATED` | Button updated to Report Off | — |
| 6 | Paper Configs | Edit capital, risk & exit mode | **PASS** | **PASS** | `PAPER_CONFIG_UPDATED` | Updated capital 7,500 and Pure TP/SL visible | — |
| 7 | Paper Configs | Clone as new inactive deployment | **PASS** | **PASS** | `PAPER_CONFIG_CLONED` | WO11CLONEUSDT cloned as Paused | — |
| 8 | Paper Configs | Archive paper deployment | **PASS** | **PASS** | `PAPER_CONFIG_ARCHIVED` | Row status updated to Archived | — |
| 9 | Paper Configs | Restore and activate archived deployment | **PASS** | **PASS** | `PAPER_CONFIG_UPDATED` | Restored to Active | — |
| 10 | Paper Configs | Permanent delete paper deployment | **PASS** | **PASS** | `PAPER_CONFIG_UPDATED, PAPER_CONFIG_PURGED` | E2EPAPERUSDT permanently deleted and removed from table | — |
| 11 | Paper Configs | Cancel pending paper order | **PASS** | **PASS** | `PAPER_ORDER_CANCELLED` | Pending order cancelled | — |
| 12 | Paper Configs | Manually close open paper position | **PASS** | **PASS** | `PAPER_POSITION_CLOSED_MANUAL` | Open position exited and removed from open positions table | — |
| 13 | Paper Configs | Trigger Emergency Stop circuit breaker | **PASS** | **PASS** | `PAPER_EMERGENCY_STOP` | Emergency stop active; Reset button shown | — |
| 14 | Paper Configs | Reset Circuit Breaker | **PASS** | **PASS** | `PAPER_BREAKER_RESET` | Breaker reset; Entries allowed | — |
| 15 | Services | Pause Paper Trading Engine | **PASS** | **PASS** | `SERVICE_PAUSED` | Resume Paper Trading Engine visible | — |
| 16 | Services | Resume Paper Trading Engine | **PASS** | **PASS** | `SERVICE_ENABLED` | Pause Paper Trading Engine visible | — |
| 17 | Services | Pause Paper Performance Reports | **PASS** | **PASS** | `SERVICE_PAUSED` | Resume Paper Performance Reports visible | — |
| 18 | Services | Resume Paper Performance Reports | **PASS** | **PASS** | `SERVICE_ENABLED` | Pause Paper Performance Reports visible | — |
| 19 | Services | Pause News + Economic Calendar AI | **PASS** | **PASS** | `SERVICE_PAUSED` | Resume News + Economic Calendar AI visible | — |
| 20 | Services | Resume News + Economic Calendar AI | **PASS** | **PASS** | `SERVICE_ENABLED` | Pause News + Economic Calendar AI visible | — |
| 21 | Services | Pause Wallet Tracker | **PASS** | **PASS** | `SERVICE_PAUSED` | Resume Wallet Tracker visible | — |
| 22 | Services | Resume Wallet Tracker | **PASS** | **PASS** | `SERVICE_ENABLED` | Pause Wallet Tracker visible | — |
| 23 | Services | Pause Market Data Collectors | **PASS** | **PASS** | `SERVICE_PAUSED` | Resume Market Data Collectors visible | — |
| 24 | Services | Resume Market Data Collectors | **PASS** | **PASS** | `SERVICE_ENABLED` | Pause Market Data Collectors visible | — |
| 25 | Services | Pause Screener | **PASS** | **FAIL** | `NONE` | Resume Screener visible | `service-pause-screener.png` (local `.gitignore`d) |
| 26 | Services | Resume Screener | **PASS** | **FAIL** | `NONE` | Pause Screener visible | `service-resume-screener.png` (local `.gitignore`d) |
| 27 | Services | Pause Telegram Outbox | **PASS** | **PASS** | `SERVICE_PAUSED` | Resume Telegram Outbox visible | — |
| 28 | Services | Resume Telegram Outbox | **PASS** | **PASS** | `SERVICE_ENABLED` | Pause Telegram Outbox visible | — |
| 29 | Screener | Save threshold override (Minimum signal RVOL) | **PASS** | **FAIL** | `NONE` | Saved override badge visible | `screener-save-override.png` (local `.gitignore`d) |
| 30 | Screener | Reset threshold override to default | **PASS** | **FAIL** | `NONE` | Override cleared | `screener-reset-override.png` (local `.gitignore`d) |
| 31 | Screener | Disable Smart Money Screener | **PASS** | **FAIL** | `NONE` | Screener disabled and persisted across Reload | `screener-disable.png` (local `.gitignore`d) |
| 32 | Screener | Enable Smart Money Screener | **PASS** | **FAIL** | `NONE` | Screener re-enabled | `screener-enable.png` (local `.gitignore`d) |
| 33 | Wallet Tracking | Track wallet | **PASS** | **FAIL** | `NONE` | WO11 Wallet row added | `wallet-track.png` (local `.gitignore`d) |
| 34 | Wallet Tracking | Edit wallet label | **PASS** | **FAIL** | `NONE` | Label updated to WO11 Renamed Wallet | `wallet-edit-label.png` (local `.gitignore`d) |
| 35 | Wallet Tracking | Enable wallet Telegram alerts | **PASS** | **FAIL** | `NONE` | Button updated to Disable Telegram | `wallet-telegram-enable.png` (local `.gitignore`d) |
| 36 | Wallet Tracking | Disable wallet Telegram alerts | **PASS** | **FAIL** | `NONE` | Button updated to Enable Telegram | `wallet-telegram-disable.png` (local `.gitignore`d) |
| 37 | Wallet Tracking | Edit wallet tracker settings | **PASS** | **FAIL** | `NONE` | Poll interval 180s visible | `wallet-settings-edit.png` (local `.gitignore`d) |
| 38 | Wallet Tracking | Untrack wallet | **PASS** | **FAIL** | `NONE` | Wallet removed from tracked list | `wallet-untrack.png` (local `.gitignore`d) |
| 39 | News AI | Save News AI guardrails | **PASS** | **PASS** | `NEWS_AI_SETTINGS_UPDATED` | Settings saved status visible | — |
| 40 | News AI | Reset News AI guardrails to defaults | **PASS** | **PASS** | `NEWS_AI_SETTINGS_RESET` | Reset to server defaults visible | — |
| 41 | News AI | Dismiss News AI signal | **PASS** | **PASS** | `NEWS_SIGNAL_DISMISSED` | Signal marked Dismissed | — |
| 42 | Custom Strategies | Create custom strategy | **PASS** | **PASS** | `CUSTOM_STRATEGY_SAVED` | Strategy card visible in Custom strategy library | — |
| 43 | Custom Strategies | Edit custom strategy | **PASS** | **PASS** | `CUSTOM_STRATEGY_UPDATED` | Updated card visible in Custom strategy library | — |
| 44 | Custom Strategies | Disable custom strategy | **PASS** | **PASS** | `CUSTOM_STRATEGY_DISABLED` | Enable strategy button shown | — |
| 45 | Custom Strategies | Enable custom strategy | **PASS** | **PASS** | `CUSTOM_STRATEGY_ENABLED` | Disable strategy button shown | — |
| 46 | Custom Strategies | Delete custom strategy | **PASS** | **PASS** | `CUSTOM_STRATEGY_DELETED` | Strategy card removed | — |
| 47 | Users | Create user account | **PASS** | **PASS** | `USER_CREATED` | wo11_operator row added | — |
| 48 | Users | Reset user password | **PASS** | **PASS** | `USER_PASSWORD_RESET` | Must reset badge visible | — |
| 49 | Users | Change user role | **PASS** | **PASS** | `USER_UPDATED` | Role updated to viewer | — |
| 50 | Users | Disable user account | **PASS** | **PASS** | `USER_UPDATED` | Status updated to Disabled | — |
| 51 | Users | Enable user account | **PASS** | **PASS** | `USER_UPDATED` | Status updated to Active | — |
| 52 | Users | Delete user account | **PASS** | **PASS** | `USER_DELETED` | User removed from table | — |
| 53 | Telegram | Save Telegram DB config | **FAIL** | **FAIL** | `NONE` | expect(locator).toContainText(expected) failed | `telegram-save-config.png` (local `.gitignore`d) |
| 54 | Telegram | Trigger Telegram test ping (expected offline failure with dummy token) | **FAIL** | **FAIL** | `NONE` | locator.click: Timeout 8000ms exceeded. | `telegram-test-ping.png` (local `.gitignore`d) |
| 55 | Master Data | Start backfill job | **PASS** | **FAIL** | `NONE` | Job row visible with status running | `master-backfill-start.png` (local `.gitignore`d) |
| 56 | Master Data | Cancel backfill job | **PASS** | **PASS** | `MASTER_DATA_JOB_CANCEL_REQUESTED` | Job status updated to cancelled | — |
| 57 | Master Data | Build features for dataset | **PASS** | **FAIL** | `NONE` | Feature build job started | `master-build-features.png` (local `.gitignore`d) |
| 58 | Master Data | Delete features only for dataset | **PASS** | **PASS** | `MASTER_DATA_DELETED` | Features deleted; row shows Missing (0) | — |
| 59 | Master Data | Delete dataset (candles + features) | **PASS** | **PASS** | `MASTER_DATA_DELETED` | Dataset row removed from coverage table | — |
