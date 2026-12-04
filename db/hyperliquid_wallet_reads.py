"""Atomic first-seen fills and bounded observed position snapshots."""
import hashlib
import json
from db.db import get_pool,_owned_cursor
from wallet_tracker.hyperliquid_public import wallet_address

def _encode(value):
    raw=json.dumps(value,sort_keys=True,separators=(",",":"),allow_nan=False)
    return raw,hashlib.sha256(raw.encode()).hexdigest()

def store_wallet_read(wallet, batch, positions):
    wallet=wallet_address(wallet)
    fills=batch["fills"]
    if len(fills)>2000 or batch["history_complete"] is not False:
        raise ValueError("Invalid fill batch")
    records=[]
    expected={}
    for fill in fills:
        raw,digest=_encode(fill)
        tid=int(fill["tid"])
        if tid in expected:
            raise ValueError("Duplicate fill identity")
        expected[tid]=digest
        records.append((wallet,tid,fill["coin"],fill["event_ms"],batch["received_ms"],digest,raw))
    snapshot,_=_encode(positions)
    conn=get_pool().get_connection()
    with _owned_cursor(conn,dictionary=True) as cur:
        if records:
            cur.executemany("""INSERT INTO hyperliquid_wallet_fills
                (wallet,tid,coin,event_ms,received_ms,payload_hash,payload)
                VALUES (%s,%s,%s,%s,%s,%s,%s)
                ON DUPLICATE KEY UPDATE tid=VALUES(tid)""",records)
            for i in range(0,len(records),200):
                ids=list(expected)[i:i+200]
                cur.execute("SELECT tid,payload_hash FROM hyperliquid_wallet_fills WHERE wallet=%s AND tid IN ("+
                            ",".join(["%s"]*len(ids))+")",(wallet,*ids))
                if {int(row["tid"]):row["payload_hash"] for row in cur.fetchall()}!={tid:expected[tid] for tid in ids}:
                    raise ValueError("Conflicting stored fill identity")
        cur.execute("""INSERT INTO hyperliquid_wallet_reads
            (wallet,received_ms,fills_start_ms,fills_end_ms,returned_count,excluded_count,response_cap_reached,position_snapshot)
            VALUES (%s,%s,%s,%s,%s,%s,%s,%s)""",
            (wallet,max(batch["received_ms"],positions["received_ms"]),batch["start_ms"],batch["end_ms"],
             batch["returned"],batch["excluded"],int(batch["response_cap_reached"]),snapshot))
        conn.commit()
    return {"observed_fills":len(records),"history_complete":False,"execution_authorized":False}
