"""Retrospective diagnostic only; frozen predictions, current historical OHLCV."""
from datetime import timezone
from collections import Counter
import math
import json
from ai.news_reaction import duration_ms, observe_reaction

def as_object(value):
    if isinstance(value, (str, bytes)):
        value = json.loads(value)
    return value if isinstance(value, dict) else {}

def replay_watch(row, cutoff_ms, fetch_candles):
    stamp = row["evaluated_at"]
    if stamp.tzinfo is None:
        stamp = stamp.replace(tzinfo=timezone.utc)
    evaluated_ms = math.ceil(stamp.timestamp() * 1000)
    if evaluated_ms > cutoff_ms:
        raise ValueError("Evaluation is after cutoff")
    context = as_object(as_object(row["evidence"]).get("market_context"))
    bias = as_object(row["model_output"]).get("bias")
    duration = duration_ms(row["timeframe"])
    candles = []
    if duration and cutoff_ms >= evaluated_ms + 4 * duration + min(120000, duration // 4):
        candles = fetch_candles(row["symbol"], row["market"], row["timeframe"],
                                evaluated_ms, evaluated_ms + 4 * duration, cutoff_ms)
    result = observe_reaction(candles, evaluated_ms, cutoff_ms, row["timeframe"], context.get("atr"), bias)
    previous = row.get("stored_status")
    comparison = "not_recorded_at_cutoff" if previous is None else (
        "same_status" if previous == result["status"] else "different_status")
    return {"evaluation_id": row["id"], "symbol": row["symbol"], "market": row["market"],
            "timeframe": row["timeframe"], "bias": bias, "evaluation_ms": evaluated_ms,
            "reaction": result, "stored_status": previous, "comparison": comparison}

def summarize_replay(rows, cutoff_ms, fetch_candles, limit):
    if type(limit) is not int or not 1 <= limit <= 500:
        raise ValueError("limit must be between 1 and 500")
    results = [replay_watch(row, cutoff_ms, fetch_candles) for row in rows[:limit]]
    statuses = Counter(r["reaction"]["status"] for r in results)
    comparisons = Counter(r["comparison"] for r in results)
    scored = sum(statuses[k] for k in ("aligned", "opposed")) + sum(
        r["reaction"]["status"] == "no_material_move" and r["bias"] in ("long","short") for r in results)
    return {"scope": "retrospective_watch_diagnostic", "cutoff_ms": cutoff_ms,
            "execution_authorized": False, "point_in_time_candle_availability_proven": False,
            "count": len(results), "truncated": len(rows) > limit,
            "statuses": dict(statuses), "comparisons": dict(comparisons),
            "scored_directional_sample": scored,
            "directional_alignment_pct": 100 * statuses["aligned"] / scored if scored else None,
            "evaluations": results}
