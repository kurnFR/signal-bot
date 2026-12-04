"""Freeze actual read inputs, not inferred exchange ingestion timestamps.

A receipt proves only what the application recorded reading. It does not
certify source authenticity, collection latency, or complete market coverage.
"""
import hashlib
import json
import math
from ai.news_reaction import duration_ms

RULESET="news_market_read_receipt_v1"
FIELDS=("open","high","low","close","volume")

def _digest(value):
    return hashlib.sha256(json.dumps(value,sort_keys=True,separators=(",",":"),allow_nan=False).encode()).hexdigest()

def normalize_bar(row, duration, read_ms, fields):
    start,end=int(row["open_time"]),int(row["close_time"])
    if (start<0 or end not in (start+duration-1,start+duration) or end>read_ms
            or row.get("is_closed")!=1):
        raise ValueError("Invalid closed candle")
    result={"open_time":start,"close_time":end,"is_closed":1}
    for field in fields:
        value=float(row[field])
        if not math.isfinite(value) or (value<0 if field=="volume" else value<=0):
            raise ValueError("Invalid candle value")
        result[field]=value
    if "high" in fields and (result["high"]<max(result["open"],result["close"])
                              or result["low"]>min(result["open"],result["close"])):
        raise ValueError("Invalid OHLC geometry")
    return result

def capture_read(rows, symbol, market, timeframe, read_ms, *, kind):
    fields=FIELDS if kind=="initial_context" else ("open","close") if kind=="reaction" else ()
    base={"ruleset":RULESET,"kind":kind,"symbol":symbol,"market":market,"timeframe":timeframe,
          "read_completed_ms":read_ms,"source_ingestion_time_known":False,
          "independently_verified":False,"execution_authorized":False}
    duration=duration_ms(timeframe)
    try:
        if not duration or not fields or type(read_ms) is not int or not 1<=len(rows)<=50:
            raise ValueError
        bars=[normalize_bar(row,duration,read_ms,fields) for row in rows]
        if any(b["open_time"]!=a["open_time"]+duration for a,b in zip(bars,bars[1:])):
            raise ValueError("Noncontiguous candles")
        if timeframe.endswith(("m","h","d")) and bars[0]["open_time"]%duration:
            raise ValueError("Off-grid candle")
        if kind=="reaction" and len(bars)!=3:
            raise ValueError("Reaction requires exactly three candles")
        return {**base,"status":"recorded_read","bars":bars,
                "receipt_sha256":_digest([base,bars])}
    except (KeyError,TypeError,ValueError,OverflowError):
        return {**base,"status":"invalid_or_incomplete_read","bars":[],"receipt_sha256":None}

def reconcile_read(receipt, rows):
    """Compare current values to a receipt; never overwrite the receipt."""
    base={"status":"receipt_unavailable","changed":[],"missing":[],
          "compared":0,"source_ingestion_time_known":False,"execution_authorized":False}
    if not isinstance(receipt,dict) or receipt.get("status")!="recorded_read":
        return base
    try:
        saved=receipt["bars"]
        rebuilt=capture_read(saved,receipt["symbol"],receipt["market"],receipt["timeframe"],
                             receipt["read_completed_ms"],kind=receipt["kind"])
        if rebuilt!=receipt or rebuilt["status"]!="recorded_read":
            return {**base,"status":"receipt_integrity_failure"}
        duration=duration_ms(receipt["timeframe"])
        fields=FIELDS if receipt["kind"]=="initial_context" else ("open","close")
        actual={int(row["open_time"]):row for row in rows}
        if len(actual)!=len(rows):
            raise ValueError("Duplicate candle")
        for original in saved:
            stamp=original["open_time"]
            if stamp not in actual:
                base["missing"].append(stamp)
                continue
            base["compared"]+=1
            try:
                current=normalize_bar(actual[stamp],duration,receipt["read_completed_ms"],fields)
                differences=[key for key in original if original[key]!=current[key]]
            except (KeyError,TypeError,ValueError,OverflowError):
                differences=["invalid_current_candle"]
            if differences:
                base["changed"].append({"open_time":stamp,"fields":differences})
        base["status"]="different_or_missing" if base["changed"] or base["missing"] else "matches_recorded_read"
        return base
    except (KeyError,TypeError,ValueError,OverflowError):
        return {**base,"status":"invalid_reconciliation_input"}
