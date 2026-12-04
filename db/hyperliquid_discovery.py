"""Persist bounded public trade observations, never infer cumulative volume."""
import hashlib
import json
from contextlib import closing
from db.db import get_pool,_owned_cursor
from wallet_tracker.hyperliquid_discovery import COINS, MAX_TRADES, summarize
from wallet_tracker.hyperliquid_public import integer

def _encode(value):
    raw=json.dumps(value,sort_keys=True,separators=(",",":"),allow_nan=False)
    if len(raw.encode())>2*1024*1024:
        raise ValueError("Discovery receipt exceeds size bound")
    return raw,hashlib.sha256(raw.encode()).hexdigest()

def build_receipt(coin, observation, minimum_notional="10000", limit=50):
    start=integer(observation["started_ms"],2**63-1)
    end=integer(observation["ended_ms"],2**63-1)
    rows=observation["trades"]
    capped=observation["trade_cap_reached"]
    if (coin not in COINS or not 0<start<=end or end-start>60000 or type(capped) is not bool
            or not isinstance(rows,list) or len(rows)>MAX_TRADES or capped!=(len(rows)==MAX_TRADES)
            or any(not start<=row["event_ms"]<=end for row in rows)):
        raise ValueError("Invalid discovery observation")
    report=summarize(rows,coin,minimum_notional,limit)
    return {"coin":coin,"started_ms":start,"ended_ms":end,"trade_cap_reached":capped,
            "trades":rows,"report":report,"execution_authorized":False}

def store_sample(conn,coin,observation,minimum_notional="10000",limit=50):
    receipt=build_receipt(coin,observation,minimum_notional,limit)
    raw,digest=_encode(receipt)
    try:
        with closing(conn.cursor()) as cur:
            cur.execute("SELECT DATABASE()")
            if cur.fetchone()[0]!="signal_bot_test":
                raise PermissionError("Discovery archive requires isolated signal_bot_test")
            cur.execute("""INSERT INTO hyperliquid_discovery_samples
                (coin,started_ms,ended_ms,receipt_hash,payload) VALUES (%s,%s,%s,%s,%s)
                ON DUPLICATE KEY UPDATE receipt_hash=VALUES(receipt_hash)""",
                (coin,receipt["started_ms"],receipt["ended_ms"],digest,raw))
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    return {**receipt["report"],"receipt_sha256":digest,"started_ms":receipt["started_ms"],
            "ended_ms":receipt["ended_ms"],"trade_cap_reached":receipt["trade_cap_reached"]}

def latest_sample(coin,end_ms):
    if coin not in COINS:
        raise ValueError("Invalid discovery coin")
    with _owned_cursor(get_pool().get_connection(),dictionary=True) as cur:
        cur.execute("""SELECT id,coin,started_ms,ended_ms,receipt_hash,payload
            FROM hyperliquid_discovery_samples WHERE coin=%s AND ended_ms<=%s
            ORDER BY ended_ms DESC,id DESC LIMIT 1""",(coin,end_ms))
        row=cur.fetchone()
    if not row:
        return None
    receipt=json.loads(row["payload"]) if isinstance(row["payload"],(str,bytes)) else row["payload"]
    if (_encode(receipt)[1]!=row["receipt_hash"] or any(receipt[k]!=row[k] for k in ("coin","started_ms","ended_ms"))
            or receipt["execution_authorized"] is not False):
        raise ValueError("Discovery receipt integrity failure")
    report=receipt["report"]
    rebuilt=build_receipt(coin,receipt,report["minimum_trade_notional_usdc"],report["candidate_limit"])
    if rebuilt!=receipt:
        raise ValueError("Discovery summary integrity failure")
    return {**report,"id":row["id"],"receipt_sha256":row["receipt_hash"],
            "started_ms":row["started_ms"],"ended_ms":row["ended_ms"],
            "trade_cap_reached":receipt["trade_cap_reached"],"age_ms":end_ms-row["ended_ms"]}
