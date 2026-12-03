"""Parse Bybit's public allLiquidation feed; no trading, no global totals."""
from decimal import Decimal, InvalidOperation
import hashlib
import json
import re

SYMBOLS = ("BTCUSDT", "ETHUSDT")
MAX_FRAME = 256 * 1024
MAX_LAG_MS = 120000
MAX_ITEMS = 1000

def decimal_field(value, integer_digits):
    if not isinstance(value, str) or not re.fullmatch(r"[0-9]{1,20}(?:\.[0-9]{1,10})?", value):
        raise ValueError("Malformed decimal")
    number = Decimal(value)
    if not 0 < number < Decimal(10) ** integer_digits:
        raise ValueError("Decimal outside storage bounds")
    return number

def parse_frame(message, received_ms):
    if not isinstance(message, dict) or message.get("type") != "snapshot":
        raise ValueError("Unexpected liquidation message type")
    topic = message.get("topic")
    source_ms = message.get("ts")
    items = message.get("data")
    if (topic not in tuple("allLiquidation."+s for s in SYMBOLS)
            or type(received_ms) is not int or type(source_ms) is not int
            or not 0 <= received_ms-source_ms <= MAX_LAG_MS
            or not isinstance(items,list) or not 1 <= len(items) <= MAX_ITEMS):
        raise ValueError("Invalid liquidation frame")
    # Exact frame retransmissions are deduplicated. Distinct items within one
    # frame may legitimately have identical fields; preserve their indices.
    key = hashlib.sha256(json.dumps(message,sort_keys=True,separators=(",",":"),
                                    allow_nan=False).encode()).hexdigest()
    rows = []
    for index, item in enumerate(items):
        if not isinstance(item,dict):
            raise ValueError("Invalid liquidation item")
        symbol, side, event_ms = item.get("s"),item.get("S"),item.get("T")
        if (topic != "allLiquidation."+str(symbol) or side not in ("Buy","Sell")
                or type(event_ms) is not int or not 0 <= source_ms-event_ms <= MAX_LAG_MS
                or not 0 <= received_ms-event_ms <= MAX_LAG_MS):
            raise ValueError("Invalid liquidation identity or timestamp")
        try:
            size = decimal_field(item.get("v"),20)
            price = decimal_field(item.get("p"),14)
        except InvalidOperation as exc:
            raise ValueError("Invalid liquidation decimal") from exc
        rows.append((key,index,symbol,"long" if side=="Buy" else "short",size,price,
                     event_ms,source_ms,received_ms))
    return rows
