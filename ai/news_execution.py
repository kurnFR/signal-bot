"""
News AI Overlay strategy -- Phase 3: execution.

Reads high-confidence, not-yet-acted-on signals from `news_ai_signals`
(written by ai/news_strategy_engine.py, Phase 2), applies the guardrails from
docs/NEWS_AI.md §2, and for signals that pass:
  1. computes entry/stop/target using the same ATR + R-multiple conventions
     as the technical strategies
  2. opens a real paper position through paper.engine.insert_paper_position()
     -- the same accounting path (position sizing, fees) every other
     strategy uses
  3. sends a Telegram alert via notifications.telegram_notifier.send_news_signal_alert()

Every signal this module looks at gets a final disposition recorded via
mark_news_signal_acted() -- either a paper_position_id (trade opened) or a
skip_reason (confluence block, daily cap, still waiting on a scheduled
release, market data unavailable, etc.) -- so nothing is silently dropped
and nothing gets retried forever.

Guardrails implemented here (see docs/NEWS_AI.md §2):
  - Confluence: blocked if the symbol's active technical strategy already
    has an open position (no stacking independent, possibly conflicting
    positions on the same underlying asset).
  - Daily cap: NEWS_AI_MAX_TRADES_PER_DAY, regardless of how many
    high-confidence signals fired.
  - Don't trade the pre-release gap: if trade_timing == "wait_for_reaction"
    and the underlying macro event hasn't actually released yet
    (actual_value still empty), the signal is left un-acted and retried
    next cycle rather than skipped outright -- it may become tradeable once
    the print lands.
  - Circuit breakers: reuses paper.circuit_breaker.check_circuit_breakers(),
    the same account-wide max-daily-loss / max-concurrent-positions /
    emergency-stop guard the technical strategies already go through.

Usage:
    python3 -m ai.news_execution          # continuous poll loop
    python3 -m ai.news_execution --once    # single pass, for cron/testing
"""
import logging
import sys
import os
import time
from db.service_control import pause_gate
from db.news_ai_control import get_effective_settings
import argparse
import math
from datetime import datetime, timezone
from ai.news_risk import fresh_closed_candle, fresh_news, risk_categories, observed_market_risk, utc_timestamp

sys.path.append(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from config import (
    NEWS_AI_DEFAULT_TP_R_MULTIPLE,
)
from db.db import (
    get_unacted_news_signals, get_news_event, mark_news_signal_acted,
    count_news_trades_opened_today, get_active_news_paper_config, fetch_latest_open_candle, get_pool,
    fetch_ohlcv_with_features_df, heartbeat, claim_news_signal, release_news_signal_claim,
)
from backtest.accounting import apply_entry_slippage
from config import BACKTEST_SLIPPAGE_PCT
from paper.engine import get_active_positions, insert_paper_position, OVERLAY_STRATEGIES, PAPER_ENTRY_MAX_DELAY_MS, PaperEngineAdvisoryLock
from ai.news_reaction import duration_ms
from paper.circuit_breaker import check_circuit_breakers
from notifications.telegram_notifier import send_news_signal_alert

logging.basicConfig(level=logging.INFO, format="%(asctime)s [%(levelname)s] %(message)s")
logger = logging.getLogger("news_execution")

STRATEGY_NAME = "news_ai_overlay"
assert STRATEGY_NAME in OVERLAY_STRATEGIES  # keep paper/engine.py and this module in sync


def _pending_on_release(signal, event):
    """Never treat a future scheduled release as an entry, regardless of AI timing."""
    if not event or event.get("category") != "macro_calendar":
        return False
    scheduled = utc_timestamp(event.get("scheduled_at"))
    return scheduled is None or scheduled > datetime.now(timezone.utc)


def _has_open_technical_position(symbol, market, timeframe):
    """Confluence guardrail: is there already an open position from the
    active *technical* strategy on this exact symbol/market/timeframe?"""
    for pos in get_active_positions():
        if (
            pos["symbol"] == symbol and pos["market"] == market
            and pos["timeframe"] == timeframe and pos["strategy_name"] != STRATEGY_NAME
        ):
            return True
    return False


def _compute_trade(symbol, market, timeframe, bias, time_horizon):
    """Entry = latest close, stop = ATR-based in the signal's direction,
    target = R-multiple by time_horizon. Returns None if market data isn't
    available/fresh enough to trade off of."""
    df = fetch_ohlcv_with_features_df(symbol, market, timeframe, closed_only=True, limit=50)
    if df is None or len(df) < 5:
        return None
    latest = df.iloc[-1]
    if not fresh_closed_candle(latest.get("open_time"), timeframe, time.time() * 1000):
        return None
    metrics = observed_market_risk(df["close"].tolist(), df["volume"].tolist() if "volume" in df else [], latest.get("atr"))
    if metrics is None or metrics["price_shock_candidate"] or metrics["volume_shock_candidate"]:
        return None
    atr = latest.get("atr")
    if atr is None or atr != atr or float(atr) <= 0:  # NaN/zero check
        return None
    atr = float(atr)
    entry_price = float(latest["close"])
    candle_open_time = int(latest["open_time"])
    if not all(math.isfinite(v) and v > 0 for v in (atr, entry_price)):
        return None
    direction = "LONG" if bias == "long" else "SHORT"
    settings = get_effective_settings()
    r_mult = settings.get(f"tp_r_{time_horizon}", NEWS_AI_DEFAULT_TP_R_MULTIPLE)

    stop_distance = settings["stop_atr_mult"] * atr
    if direction == "LONG":
        stop_loss = entry_price - stop_distance
        take_profit = entry_price + stop_distance * r_mult
    else:
        stop_loss = entry_price + stop_distance
        take_profit = entry_price - stop_distance * r_mult

    return {
        "direction": direction,
        "entry_price": apply_entry_slippage(entry_price, direction, BACKTEST_SLIPPAGE_PCT),
        "stop_loss": stop_loss,
        "take_profit": take_profit,
        "atr_at_signal": atr,
        "current_close": entry_price,
        "candle_open_time": candle_open_time,
    }


def _entry_window(signal, event, now_ms):
    """First UTC-grid execution candle strictly after the frozen model decision."""
    timeframe = signal.get("timeframe")
    interval = duration_ms(timeframe)
    created = utc_timestamp(signal.get("created_at"))
    scheduled = utc_timestamp(event.get("scheduled_at"))
    if not interval or not timeframe.endswith(("m", "h", "d")) or created is None or scheduled is None or created < scheduled:
        return "invalid", None
    expected = (math.floor(created.timestamp()*1000) // interval + 1) * interval
    if now_ms < expected:
        return "pending", expected
    if now_ms - expected > min(PAPER_ENTRY_MAX_DELAY_MS, interval-1):
        return "expired", expected
    return "ready", expected


def _next_open_trade(signal, event, proposed):
    """Never enter on an already closed signal bar or before the model decision."""
    interval = duration_ms(signal.get("timeframe"))
    created = utc_timestamp(signal.get("created_at"))
    scheduled = utc_timestamp(event.get("scheduled_at"))
    if not interval or created is None or scheduled is None or created < scheduled:
        return None
    candle = fetch_latest_open_candle(signal["symbol"], signal["market"], signal["timeframe"])
    if not candle:
        return None
    try:
        opened = int(candle["open_time"])
        now_ms = int(time.time() * 1000)
        state, expected = _entry_window(signal, event, now_ms)
        if state != "ready" or opened != expected or opened != proposed["candle_open_time"] + interval:
            return None
        opening = float(candle["open"])
        current = float(candle["close"])
        if not all(math.isfinite(v) and v > 0 for v in (opening, current)):
            return None
        direction = proposed["direction"]
        entry = apply_entry_slippage(opening, direction, BACKTEST_SLIPPAGE_PCT)
        settings = get_effective_settings()
        distance = proposed["atr_at_signal"] * settings["stop_atr_mult"]
        reward = distance * settings.get(f"tp_r_{signal.get('time_horizon')}", NEWS_AI_DEFAULT_TP_R_MULTIPLE)
        sign = 1 if direction == "LONG" else -1
        stop, target = entry-sign*distance, entry+sign*reward
        if not all(math.isfinite(v) and v > 0 for v in (entry, stop, target, distance, reward)):
            return None
        return {**proposed, "entry_price": entry, "stop_loss": stop, "take_profit": target,
                "current_close": current, "candle_open_time": opened}
    except (TypeError, ValueError, KeyError, OverflowError):
        return None


def process_signal(signal):
    """Process one signal with an atomic DB claim.

    Multiple execution workers may poll at the same time; only the worker
    that successfully claims the signal is allowed to make the final
    disposition. A claim is released only for the deliberate pending-macro
    retry path.
    """
    if not claim_news_signal(signal["id"]):
        return False

    symbol, market, timeframe = signal["symbol"], signal.get("market"), signal.get("timeframe")
    if not market or not timeframe:
        # Signals written before the Phase 3 migration added these columns.
        mark_news_signal_acted(signal["id"], skip_reason="missing_market_timeframe")
        return False

    event = get_news_event(signal["news_event_id"]) if signal.get("news_event_id") else None
    if not event or (event.get("category") == "crypto_news" and not fresh_news(event, datetime.now(timezone.utc))):
        mark_news_signal_acted(signal["id"], skip_reason="missing_or_stale_news_event")
        return False
    if event.get("category") not in {"crypto_news", "macro_calendar"}:
        mark_news_signal_acted(signal["id"], skip_reason="unsupported_news_category")
        return False
    if signal.get("bias") not in {"long", "short"}:
        mark_news_signal_acted(signal["id"], skip_reason="invalid_bias")
        return False
    if signal.get("trade_timing") not in {"trade_immediately", "wait_for_reaction"}:
        mark_news_signal_acted(signal["id"], skip_reason="invalid_trade_timing")
        return False
    if event.get("category") == "crypto_news":
        reason = "systemic_risk_watch_only" if risk_categories(event.get("headline")) else "news_evidence_unverified"
        mark_news_signal_acted(signal["id"], skip_reason=reason)
        return False
    if signal.get("trade_timing") == "wait_for_reaction" and event.get("category") != "macro_calendar":
        # No deterministic post-news confirmation exists yet. Never treat a watch as an entry.
        mark_news_signal_acted(signal["id"], skip_reason="reaction_confirmation_unavailable")
        return False
    if event.get("category") == "macro_calendar" and utc_timestamp(event.get("scheduled_at")) is None:
        mark_news_signal_acted(signal["id"], skip_reason="invalid_macro_timestamp")
        return False
    if _pending_on_release(signal, event):
        logger.info(f"{symbol}: signal #{signal['id']} waiting on scheduled release, retrying later")
        release_news_signal_claim(signal["id"])
        return False  # deliberately not marked acted -- retry next cycle

    if event.get("category") == "macro_calendar":
        scheduled = utc_timestamp(event.get("scheduled_at"))
        actual = event.get("actual_value")
        if not fresh_news({"published_at": scheduled}, datetime.now(timezone.utc)) or actual is None or not str(actual).strip():
            mark_news_signal_acted(signal["id"], skip_reason="macro_release_unverified_or_stale")
            return False
    if signal.get("trade_timing") == "wait_for_reaction":
        # A released macro event alone is not a confirmed market reaction.
        mark_news_signal_acted(signal["id"], skip_reason="reaction_confirmation_unavailable")
        return False

    cfg = get_active_news_paper_config(symbol, market, timeframe)
    if cfg is None:
        mark_news_signal_acted(signal["id"], skip_reason="inactive_news_overlay_config")
        return False
    confidence = signal.get("confidence")
    if type(confidence) is not int or not get_effective_settings()["min_confidence"] <= confidence <= 100:
        mark_news_signal_acted(signal["id"], skip_reason="invalid_or_low_confidence")
        return False

    if _has_open_technical_position(symbol, market, timeframe):
        logger.info(f"{symbol}: signal #{signal['id']} blocked -- technical strategy already has an open position")
        mark_news_signal_acted(signal["id"], skip_reason="confluence_blocked")
        return False

    opened_today = count_news_trades_opened_today(STRATEGY_NAME)
    max_trades_per_day = get_effective_settings()["max_trades_per_day"]
    if opened_today >= max_trades_per_day:
        logger.info(f"{symbol}: signal #{signal['id']} skipped -- daily cap reached ({opened_today}/{max_trades_per_day})")
        mark_news_signal_acted(signal["id"], skip_reason="daily_cap_reached")
        return False

    allowed, breaker_msg = check_circuit_breakers()
    if not allowed:
        logger.info(f"{symbol}: signal #{signal['id']} skipped -- circuit breaker: {breaker_msg}")
        mark_news_signal_acted(signal["id"], skip_reason=f"circuit_breaker:{breaker_msg}")
        return False

    state, _ = _entry_window(signal, event, int(time.time() * 1000))
    if state == "pending":
        release_news_signal_claim(signal["id"])
        return False
    if state != "ready":
        mark_news_signal_acted(signal["id"], skip_reason="fresh_entry_unavailable")
        return False

    trade = _compute_trade(symbol, market, timeframe, signal["bias"], signal.get("time_horizon"))
    if trade is None:
        logger.warning(f"{symbol}: signal #{signal['id']} skipped -- market data/ATR unavailable")
        mark_news_signal_acted(signal["id"], skip_reason="market_data_unavailable")
        return False

    trade = _next_open_trade(signal, event, trade)
    if trade is None:
        mark_news_signal_acted(signal["id"], skip_reason="fresh_entry_unavailable")
        return False

    # Serialize with the regular paper engine, then recheck the exact deployment
    # under row lock; a paused/archived config cannot be silently recreated.
    with PaperEngineAdvisoryLock() as lock:
        if not lock.is_owned():
            release_news_signal_claim(signal["id"])
            return False
        conn = get_pool().get_connection()
        try:
            current_cfg = get_active_news_paper_config(symbol, market, timeframe, connection=conn)
            if current_cfg is None or current_cfg["id"] != cfg["id"]:
                conn.rollback()
                mark_news_signal_acted(signal["id"], skip_reason="inactive_news_overlay_config")
                return False
            # Recheck risk limits and entry freshness after acquiring the engine lock.
            if (not check_circuit_breakers()[0]
                    or count_news_trades_opened_today(STRATEGY_NAME) >= get_effective_settings()["max_trades_per_day"]
                    or _has_open_technical_position(symbol, market, timeframe)):
                conn.rollback()
                mark_news_signal_acted(signal["id"], skip_reason="paper_guardrail_changed")
                return False
            now_ms = int(time.time() * 1000)
            entry_time = trade["candle_open_time"]
            if _entry_window(signal, event, now_ms) != ("ready", entry_time) or not lock.is_owned():
                conn.rollback()
                mark_news_signal_acted(signal["id"], skip_reason="fresh_entry_unavailable")
                return False
            # Atomically bind position creation and disposition to the claimed signal.
            with conn.cursor(dictionary=True) as cur:
                cur.execute("SELECT acted_on, processing_at FROM news_ai_signals WHERE id=%s FOR UPDATE", (signal["id"],))
                claimed = cur.fetchone()
                if not claimed or claimed["acted_on"] or not claimed["processing_at"]:
                    conn.rollback()
                    return False
                cur.execute("SELECT 1 FROM paper_trades WHERE config_id=%s AND entry_time=%s LIMIT 1",
                            (current_cfg["id"], entry_time))
                duplicate = cur.fetchone() is not None
                new_id = None if duplicate else insert_paper_position(
                    current_cfg, trade, trade["current_close"], entry_time, connection=conn)
                cur.execute("""UPDATE news_ai_signals SET acted_on=1, processing_at=NULL,
                            paper_position_id=%s, skip_reason=%s WHERE id=%s AND acted_on=0""",
                            (new_id, None if new_id else "duplicate_or_exposure_blocked", signal["id"]))
                if cur.rowcount != 1:
                    conn.rollback()
                    return False
            conn.commit()
            cfg = current_cfg
        except Exception:
            conn.rollback()
            raise
        finally:
            conn.close()
    if not new_id:
        logger.info(f"{symbol}: signal #{signal['id']} -- insert_paper_position reported a duplicate/no-op")
        return False

    logger.info(
        f"{symbol}: OPENED news_ai_overlay position #{new_id} ({trade['direction']}) "
        f"from signal #{signal['id']} (confidence={signal['confidence']})"
    )
    try:
        if not cfg.get("telegram_enabled"):
            return True
        send_news_signal_alert(
            symbol=symbol, market=market, timeframe=timeframe, direction=trade["direction"],
            entry_price=trade["entry_price"], stop_loss=trade["stop_loss"], take_profit=trade["take_profit"],
            confidence=signal["confidence"], reasoning=signal.get("reasoning"),
            invalidation_condition=signal.get("invalidation_condition"),
            trigger_headline=event.get("headline") if event else None,
            time_horizon=signal.get("time_horizon"),
        )
    except Exception as tel_err:
        logger.warning(f"Telegram news signal alert failed: {tel_err}")
    return True


def poll_once():
    signals = get_unacted_news_signals(limit=20)
    if not signals:
        heartbeat("news_execution", detail="0 pending signals")
        return
    opened = 0
    for signal in signals:
        try:
            if process_signal(signal):
                opened += 1
        except Exception as e:
            # Transient DB/API failures must not permanently discard a signal.
            # The atomic claim will expire after 10 minutes, allowing retry.
            logger.error(f"process_signal failed for signal #{signal['id']}: {e}", exc_info=True)
    heartbeat("news_execution", detail=f"{len(signals)} signals processed, {opened} positions opened")
    logger.info(f"Cycle complete: {len(signals)} signals processed, {opened} positions opened")


def run(once=False):
    while True:
        interval = get_effective_settings()["execution_poll_interval_seconds"]
        if not once and pause_gate("news_ai", "news_execution", interval):
            continue
        start = time.time()
        try:
            poll_once()
        except Exception as e:
            logger.error(f"poll_once failed: {e}")
            heartbeat("news_execution", status="error", detail=str(e))
        if once:
            return
        elapsed = time.time() - start
        time.sleep(max(0, interval - elapsed))


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--once", action="store_true", help="Run a single pass instead of polling forever")
    args = parser.parse_args()
    run(once=args.once)
