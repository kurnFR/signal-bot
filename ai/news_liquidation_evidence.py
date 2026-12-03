"""Describe exchange-reported observations without implying full coverage."""
from decimal import Decimal, InvalidOperation
import math

def summarize_liquidations(rows, as_of_ms):
    base = {"source":"bybit_public_linear","coverage":"unknown",
            "window_start_ms":as_of_ms-3600000,"window_end_ms":as_of_ms,
            "observed_records":None,"long_records":None,"short_records":None,
            "long_size_at_bankruptcy_price_usdt":None,"short_size_at_bankruptcy_price_usdt":None,
            "last_event_ms":None,"truncated":False,
            "global_liquidation_total":None,"execution_authorized":False}
    if not rows:
        return {**base,"status":"no_observations_available"}
    if len(rows)>500:
        return {**base,"status":"sample_limit_exceeded","truncated":True}
    totals = {"long":Decimal(0),"short":Decimal(0)}
    counts = {"long":0,"short":0}
    latest = 0
    try:
        for row in rows:
            stamp, received = row["event_ms"],row["received_ms"]
            side = row["position_side"]
            if (type(stamp) is not int or type(received) is not int
                    or not as_of_ms-3600000 < stamp <= received <= as_of_ms
                    or side not in counts):
                raise ValueError
            size, price = Decimal(str(row["executed_size"])),Decimal(str(row["bankruptcy_price"]))
            if not all(v.is_finite() and v>0 for v in (size,price)):
                raise ValueError
            counts[side]+=1
            totals[side]+=size*price
            latest=max(latest,stamp)
        values = {side:float(value) for side,value in totals.items()}
        if not all(math.isfinite(v) for v in values.values()):
            raise ValueError
    except (InvalidOperation,ValueError,TypeError,KeyError,OverflowError):
        return {**base,"status":"invalid_observations"}
    return {**base,"status":"partial_observations","observed_records":len(rows),
            "long_records":counts["long"],"short_records":counts["short"],
            "long_size_at_bankruptcy_price_usdt":values["long"] if counts["long"] else None,
            "short_size_at_bankruptcy_price_usdt":values["short"] if counts["short"] else None,
            "last_event_ms":latest}
