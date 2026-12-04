"""Point-in-time futures evidence. Missing observations are not zero."""
import math

def summarize_open_interest(rows, as_of_ms, horizon_ms=3600000, tolerance_ms=300000):
    """Compare fresh OI with a sample near one hour earlier, in identical units."""
    unknown = {"oi_contracts": None, "oi_event_ms": None,
               "oi_change_1h_pct": None, "oi_baseline_event_ms": None}
    try:
        as_of_ms = int(as_of_ms)
        values = {}
        for row in rows:
            stamp, value = int(row["event_time"]), float(row["open_interest"])
            if stamp > as_of_ms or not math.isfinite(value) or value <= 0:
                continue
            if stamp in values and values[stamp] != value:
                return unknown
            values[stamp] = value
        if not values:
            return unknown
        latest = max(values)
        if as_of_ms - latest > tolerance_ms:
            return unknown
        result = {**unknown, "oi_contracts": values[latest], "oi_event_ms": latest}
        target = latest - horizon_ms
        candidates = [t for t in values if target - tolerance_ms <= t <= target]
        if not candidates:
            return result
        baseline = max(candidates)
        change = 100 * (values[latest] / values[baseline] - 1)
        if not math.isfinite(change):
            return result
        return {**result, "oi_change_1h_pct": change, "oi_baseline_event_ms": baseline}
    except (TypeError, ValueError, KeyError, OverflowError):
        return unknown
