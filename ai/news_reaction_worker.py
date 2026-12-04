"""Observe closed-candle reactions without trading or sending notifications."""
import logging
import time
import json
import math
from datetime import timezone

from config import TIMEFRAMES
from ai.news_reaction import duration_ms, observe_reaction
from ai.news_market_provenance import capture_read
from ai.news_evidence_fusion import assess_reaction
from db.news_reactions import due_evaluations, reaction_candles, store_reaction
from db.service_control import pause_gate
from db.db import heartbeat

logger = logging.getLogger("news_reaction_worker")
INTERVAL_SECONDS = 60
# Include screener-scale timeframes as well as configured strategy timeframes.
REACTION_TIMEFRAMES = tuple(dict.fromkeys(["1m", "5m", *TIMEFRAMES]))

def _object(value):
    if isinstance(value, (str, bytes)):
        value = json.loads(value)
    return value if isinstance(value, dict) else {}

def poll_once(now_ms=None):
    explicit_clock = now_ms is not None
    now_ms = int(time.time() * 1000) if now_ms is None else int(now_ms)
    finalized = 0
    errors = 0
    for timeframe in REACTION_TIMEFRAMES:
        duration = duration_ms(timeframe)
        if duration is None:
            continue
        delay = 4 * duration + min(120000, duration // 4)
        for row in due_evaluations(timeframe, now_ms - delay):
            try:
                stamp = row["evaluated_at"]
                if stamp.tzinfo is None:
                    stamp = stamp.replace(tzinfo=timezone.utc)
                evaluated_ms = math.ceil(stamp.timestamp() * 1000)
                evidence = _object(row["evidence"])
                context = _object(evidence.get("market_context"))
                model = _object(row["model_output"])
                bias = model.get("bias")
                candles = reaction_candles(row["symbol"], row["market"], timeframe,
                                           evaluated_ms, evaluated_ms + 4 * duration, now_ms)
                read_ms = now_ms if explicit_clock else int(time.time()*1000)
                result = observe_reaction(candles, evaluated_ms, read_ms, timeframe,
                                          context.get("atr"), bias)
                if result["status"] != "pending":
                    # This may be retrospective after worker downtime. Never label it as a live entry.
                    result.update({"evaluation_ms": evaluated_ms, "observed_ms": read_ms,
                                   "window_ms": 4 * duration, "baseline_atr": context.get("atr") if result["status"] != "insufficient_data" else None,
                                   "observation_only": True, "execution_authorized": False})
                    selected = sorted((c for c in candles if evaluated_ms <= int(c["open_time"]) < evaluated_ms + 4*duration), key=lambda c: int(c["open_time"]))[:3]
                    result["market_read_receipt"] = capture_read(selected, row["symbol"], row["market"], timeframe, read_ms, kind="reaction")
                    result["confirmation"] = assess_reaction(evidence.get("fusion"), model, result,
                        evidence.get("min_confidence"), evaluated_ms, read_ms, timeframe)
                    store_reaction(row["id"], read_ms, result)
                    finalized += 1
            except Exception:
                errors += 1
                logger.exception("Reaction evaluation failed for id=%s", row.get("id"))
    heartbeat("news_reaction_worker", status="error" if errors else "ok",
              detail=f"Processed {finalized} reaction observations; {errors} errors")
    return finalized

def run():
    while True:
        if pause_gate("news_ai", "news_reaction_worker", INTERVAL_SECONDS):
            continue
        start = time.monotonic()
        try:
            poll_once()
        except Exception:
            logger.exception("Reaction observation cycle failed")
            heartbeat("news_reaction_worker", status="error", detail="Reaction observation cycle failed")
        time.sleep(max(0, INTERVAL_SECONDS - (time.monotonic() - start)))
