"""Atomic first-seen fills and bounded observed position snapshots."""
import hashlib
import json
from contextlib import contextmanager, closing
from db.db import get_pool,_owned_cursor
from wallet_tracker.hyperliquid_public import MAX_FILLS, wallet_address

def _encode(value):
    raw=json.dumps(value,sort_keys=True,separators=(",",":"),allow_nan=False)
    return raw,hashlib.sha256(raw.encode()).hexdigest()

@contextmanager
def _write_cursor(connection):
    if connection is None:
        conn=get_pool().get_connection()
        with _owned_cursor(conn,dictionary=True) as cur:
            yield conn,cur
    else:
        with closing(connection.cursor(dictionary=True)) as cur:
            try:
                yield connection,cur
            except Exception:
                connection.rollback()
                raise

def latest_wallet_read(wallet, connection):
    with closing(connection.cursor(dictionary=True)) as cur:
        cur.execute("""SELECT fills_start_ms,fills_end_ms,response_cap_reached
            FROM hyperliquid_wallet_reads WHERE wallet=%s ORDER BY received_ms DESC,id DESC LIMIT 1""",
            (wallet_address(wallet),))
        row=cur.fetchone()
    connection.commit()
    return row

def _insert_fills(cur, wallet, fills, received_ms):
    records=[]
    expected={}
    for fill in fills:
        raw,digest=_encode(fill)
        tid=int(fill["tid"])
        if tid in expected:
            raise ValueError("Duplicate fill identity")
        expected[tid]=digest
        records.append((wallet,tid,fill["coin"],fill["event_ms"],received_ms,digest,raw))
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


def store_stream_fills(connection, wallet, fills, received_ms):
    """Archive WebSocket observations without advancing a REST request window."""
    wallet = wallet_address(wallet)
    if len(fills) > MAX_FILLS:
        raise ValueError("Invalid fill batch")
    with _write_cursor(connection) as (conn, cur):
        _insert_fills(cur, wallet, fills, received_ms)
        conn.commit()


def store_wallet_read(wallet, batch, positions, *, connection=None):
    wallet=wallet_address(wallet)
    fills=batch["fills"]
    if len(fills)>MAX_FILLS or batch["history_complete"] is not False:
        raise ValueError("Invalid fill batch")
    snapshot,_=_encode(positions)
    with _write_cursor(connection) as (conn,cur):
        _insert_fills(cur,wallet,fills,batch["received_ms"])
        cur.execute("""INSERT INTO hyperliquid_wallet_reads
            (wallet,received_ms,fills_start_ms,fills_end_ms,returned_count,excluded_count,response_cap_reached,position_snapshot,prior_gap_ms,previous_capped)
            VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)""",
            (wallet,max(batch["received_ms"],positions["received_ms"]),batch["start_ms"],batch["end_ms"],
             batch["returned"],batch["excluded"],int(batch["response_cap_reached"]),snapshot,
             batch.get("prior_gap_ms"),None if batch.get("previous_capped") is None else int(batch["previous_capped"])))
        conn.commit()
    return {"observed_fills":len(fills),"history_complete":False,"execution_authorized":False}


def wallet_performance(wallet, start_ms, end_ms, coin=None):
    """Bounded as-of archive query; never count fills first received after cutoff."""
    from wallet_tracker.hyperliquid_performance import summarize_fills, MAX_ROWS
    wallet=wallet_address(wallet)
    # Validate before querying.
    summarize_fills(wallet,[],start_ms,end_ms,coin)
    params=[wallet,start_ms,end_ms,end_ms]
    where="wallet=%s AND event_ms BETWEEN %s AND %s AND received_ms<=%s"
    if coin is not None:
        where+=" AND coin=%s"
        params.append(coin)
    with _owned_cursor(get_pool().get_connection(),dictionary=True) as cur:
        cur.execute("SELECT tid,coin,event_ms,payload_hash,payload FROM hyperliquid_wallet_fills WHERE "+
                    where+" ORDER BY event_ms,tid LIMIT %s",(*params,MAX_ROWS+1))
        stored=cur.fetchall()
    if len(stored)>MAX_ROWS:
        return summarize_fills(wallet,[None]*(MAX_ROWS+1),start_ms,end_ms,coin)
    rows=[]
    for row in stored:
        value=json.loads(row["payload"]) if isinstance(row["payload"],(str,bytes)) else row["payload"]
        if (_encode(value)[1]!=row["payload_hash"] or str(row["tid"])!=value["tid"]
                or row["coin"]!=value["coin"] or row["event_ms"]!=value["event_ms"]):
            raise ValueError("Archived fill integrity failure")
        rows.append(value)
    return summarize_fills(wallet,rows,start_ms,end_ms,coin)
