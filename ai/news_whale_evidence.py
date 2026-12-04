"""Partial provider alert sample; no net flow or inferred trade direction."""
from decimal import Decimal,InvalidOperation
import math
DIRECTIONS=("to_labelled_exchange","from_labelled_exchange","same_exchange",
            "exchange_to_exchange","ambiguous","unclassified")

def summarize_whale_observations(asset,rows,cutoff_ms):
    base={"source":"whale_alert","asset":asset,"scope":"native_transfer_alerts",
          "minimum_alert_usd":1000000,"coverage":"unknown","observed_records":None,
          "window_start_ms":cutoff_ms-3600000,"window_end_ms":cutoff_ms,
          "groups":None,"last_event_ms":None,"exchange_net_flow_usd":None,
          "execution_authorized":False,"independently_verified":False}
    if asset not in ("BTC","ETH"):
        return {**base,"status":"unsupported_asset"}
    if not rows:
        return {**base,"status":"no_observations_available"}
    if len(rows)>500:
        return {**base,"status":"sample_limit_exceeded"}
    groups={}
    try:
        latest=0
        for row in rows:
            event,received=row["event_ms"],row["received_ms"]
            direction=row["direction"]
            value=Decimal(str(row["reported_value_usd"]))
            if (type(event) is not int or type(received) is not int
                    or not cutoff_ms-3600000<event<=received<=cutoff_ms
                    or direction not in DIRECTIONS or not value.is_finite()
                    or not Decimal("1000000")<=value<Decimal("1e20")):
                raise ValueError
            group=groups.setdefault(direction,{"count":0,"reported_value_usd":Decimal(0)})
            group["count"]+=1
            group["reported_value_usd"]+=value
            latest=max(latest,event)
        for group in groups.values():
            group["reported_value_usd"]=float(group["reported_value_usd"])
            if not math.isfinite(group["reported_value_usd"]):
                raise ValueError
    except (KeyError,TypeError,ValueError,InvalidOperation,OverflowError):
        return {**base,"status":"invalid_observations"}
    return {**base,"status":"partial_observations","observed_records":len(rows),
            "last_event_ms":latest,"groups":groups}
