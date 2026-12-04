"""Point-in-time reported ETF evidence; never infer spot-market sales."""
from datetime import date, datetime, timezone
from decimal import Decimal, InvalidOperation
from zoneinfo import ZoneInfo
import math

NY = ZoneInfo("America/New_York")
MAX_POLL_AGE_MS = 3*3600000
MAX_DAY_AGE = 5

def summarize_etf_flows(asset, rows, cutoff_ms):
    base = {"source":"sosovalue", "scope":"us_spot_etf", "asset":asset,
            "net_flow_usd":None, "trading_day":None, "retrieved_ms":None,
            "latest_reported_day":None,"newer_unknown_day":False,
            "independently_verified":False,"execution_authorized":False}
    if asset not in ("BTC","ETH"):
        return {**base,"status":"unsupported_asset"}
    if not rows:
        return {**base,"status":"no_observations_available"}
    try:
        if len(rows)>10:
            raise ValueError
        today=datetime.fromtimestamp(cutoff_ms/1000,timezone.utc).astimezone(NY).date()
        stamp=rows[0]["received_ms"]
        if type(stamp) is not int or not 0 <= cutoff_ms-stamp:
            raise ValueError
        days={}
        for row in rows:
            day=row["trading_day"]
            if type(day) is not date or day>today or day.weekday()>=5 or day in days or row["received_ms"]!=stamp:
                raise ValueError
            raw=row["net_flow_usd"]
            if raw is not None:
                if day>=today or isinstance(raw,bool):
                    raise ValueError
                raw=Decimal(str(raw))
                if not raw.is_finite() or abs(raw)>=Decimal("1e22"):
                    raise ValueError
            days[day]=raw
        newest=max(days)
        base.update(retrieved_ms=stamp,latest_reported_day=newest.isoformat())
        if cutoff_ms-stamp>MAX_POLL_AGE_MS:
            return {**base,"status":"stale_poll"}
        known=[d for d in days if days[d] is not None]
        if not known:
            return {**base,"status":"flow_unknown"}
        latest=max(known)
        if (today-latest).days>MAX_DAY_AGE:
            return {**base,"status":"stale_trading_day"}
        amount=float(days[latest])
        if not math.isfinite(amount):
            raise ValueError
        return {**base,"status":"provider_reported","trading_day":latest.isoformat(),
                "net_flow_usd":amount,"newer_unknown_day":latest<newest}
    except (KeyError,TypeError,ValueError,OverflowError,InvalidOperation):
        return {**base,"status":"invalid_observations"}
