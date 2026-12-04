"""Pure risk screening helpers; headline matches are candidates, not verified facts."""
import re
import math
from statistics import median
from datetime import datetime, timezone, timedelta

SYSTEMIC_PATTERNS = {
    "cryptography": r"\b(?:quantum|cryptograph\w*|private key exploit)\b",
    "stablecoin": r"\b(?:stablecoin|usdt|usdc)\b.*\b(?:depeg\w*|insolven\w*)\b",
    "liquidation": r"\b(?:liquidation cascade|mass liquidations|market crash)\b",
    "exchange": r"\bexchange\b.*\b(?:hack\w*|insolven\w*|bankrupt\w*)\b",
}

def risk_categories(headline):
    return sorted(k for k, p in SYSTEMIC_PATTERNS.items()
                  if re.search(p, headline or "", re.I))

def utc_timestamp(value):
    try:
        if isinstance(value, str):
            value = datetime.fromisoformat(value.replace("Z", "+00:00"))
        if not isinstance(value, datetime):
            return None
        return value.replace(tzinfo=timezone.utc) if value.tzinfo is None else value.astimezone(timezone.utc)
    except (ValueError, TypeError, OverflowError):
        return None

def fresh_news(event, now, max_age=timedelta(hours=6)):
    stamp = utc_timestamp(event.get("published_at"))
    return stamp is not None and timedelta(0) <= now - stamp <= max_age

def relevant_crypto(event, base):
    tags = {s.strip().upper() for s in (event.get("symbols") or "").split(",")}
    return base.upper() in tags or bool(risk_categories(event.get("headline")))

def fresh_closed_candle(open_time_ms, timeframe, now_ms, grace_ms=120000):
    """Accept only the latest expected closed candle, with ingestion grace."""
    match = re.fullmatch(r"([1-9][0-9]*)([mhdw])", timeframe or "")
    if not match:
        return False
    try:
        duration = int(match[1]) * {"m": 60000, "h": 3600000, "d": 86400000, "w": 604800000}[match[2]]
        age = int(now_ms) - (int(open_time_ms) + duration)
        return 0 <= age < duration + min(grace_ms, duration // 4)
    except (ValueError, TypeError, OverflowError):
        return False


def observed_market_risk(closes, volumes, atr):
    """Closed-candle measurements only; never infer liquidation or causality."""
    try:
        prices = [float(v) for v in closes[-5:]]
        atr = float(atr)
        if len(prices) != 5 or not all(math.isfinite(v) and v > 0 for v in prices + [atr]):
            return None
    except (TypeError, ValueError, OverflowError):
        return None
    change = prices[-1] - prices[-2]
    rvol = None
    try:
        sample = [float(v) for v in volumes[-21:]]
        if len(sample) == 21 and all(math.isfinite(v) and v >= 0 for v in sample):
            baseline = median(sample[:-1])
            if baseline > 0:
                rvol = sample[-1] / baseline
    except (TypeError, ValueError, OverflowError):
        pass
    return {
        "return_1_candle_pct": 100 * change / prices[-2],
        "return_4_candles_pct": 100 * (prices[-1] / prices[0] - 1),
        "absolute_move_atr": abs(change) / atr,
        "relative_volume_20_median": rvol,
        "price_shock_candidate": abs(change) >= 2 * atr,
        "volume_shock_candidate": None if rvol is None else rvol >= 3,
    }
