"""Deterministic post-evaluation price reaction, not causal or trade evidence."""
import math
import re

def duration_ms(timeframe):
    if not isinstance(timeframe, str) or len(timeframe) > 8:
        return None
    match = re.fullmatch(r"([1-9][0-9]*)([mhdw])", timeframe)
    return int(match[1]) * {"m": 60000, "h": 3600000, "d": 86400000, "w": 604800000}[match[2]] if match else None

def observe_reaction(rows, evaluated_ms, as_of_ms, timeframe, atr, bias):
    """Use exactly the first three complete post-evaluation candles.
    No partial/overlapping/future candles or gaps may establish a reaction.
    """
    duration = duration_ms(timeframe)
    unknown = {"status": "insufficient_data", "direction": None, "move_atr": None,
               "return_pct": None, "first_open_ms": None, "last_close_ms": None}
    if not duration:
        return unknown
    # Wait until even the latest possible third candle has closed, plus bounded ingestion grace.
    if as_of_ms < evaluated_ms + 4 * duration + min(120000, duration // 4):
        return {**unknown, "status": "pending"}
    try:
        atr = float(atr)
        if not math.isfinite(atr) or atr <= 0:
            return unknown
        selected = sorted((r for r in rows if evaluated_ms <= int(r["open_time"]) <
                           evaluated_ms + 4 * duration), key=lambda r: int(r["open_time"]))[:3]
        if len(selected) != 3:
            return unknown
        first = int(selected[0]["open_time"])
        # Intraday exchange candles must be aligned to UTC interval boundaries.
        # Weekly candles have a different epoch anchor; retain cadence checks.
        if first >= evaluated_ms + duration or (timeframe.endswith(("m", "h")) and first % duration != 0):
            return unknown
        for i, row in enumerate(selected):
            start, end = int(row["open_time"]), int(row["close_time"])
            if (start != first + i * duration or end not in (start + duration - 1, start + duration)
                    or end > as_of_ms or row.get("is_closed") != 1):
                return unknown
            if not all(math.isfinite(float(row[k])) and float(row[k]) > 0 for k in ("open", "close")):
                return unknown
        opening, closing = float(selected[0]["open"]), float(selected[-1]["close"])
        move = (closing - opening) / atr
        ret = 100 * (closing / opening - 1)
        if not math.isfinite(move) or not math.isfinite(ret):
            return unknown
        direction = "up" if move >= 1 else "down" if move <= -1 else "flat"
        status = "no_material_move" if direction == "flat" else "direction_observed"
        if direction != "flat" and bias in ("long", "short"):
            status = "aligned" if (bias == "long") == (direction == "up") else "opposed"
        return {"status": status, "direction": direction, "move_atr": move,
                "return_pct": ret, "first_open_ms": first,
                "last_close_ms": int(selected[-1]["close_time"])}
    except (ValueError, TypeError, KeyError, OverflowError):
        return unknown
