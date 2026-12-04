"""Store exact observed response pairs, not speculative unique ledger events."""
import json
import hashlib
from contextlib import closing
from wallet_tracker.hyperliquid_public import wallet_address
from wallet_tracker.hyperliquid_ledger import summarize_ledger

def store_ledger_read(conn,wallet,funding,ledger):
    wallet=wallet_address(wallet)
    summary=summarize_ledger(funding,ledger)
    end=summary["end_ms"]
    if any(type(x.get("received_ms")) is not int or x["received_ms"]<end for x in (funding,ledger)):
        raise ValueError("Invalid receipt clock")
    receipt={"wallet":wallet,"funding":funding,"nonfunding":ledger,"summary":summary}
    raw=json.dumps(receipt,sort_keys=True,separators=(",",":"),allow_nan=False)
    if len(raw.encode())>4*1024*1024:
        raise ValueError("Ledger receipt exceeds storage bound")
    digest=hashlib.sha256(raw.encode()).hexdigest()
    try:
        with closing(conn.cursor()) as cur:
            cur.execute("""INSERT INTO hyperliquid_wallet_ledger_reads
                (wallet,start_ms,end_ms,received_ms,receipt_hash,payload)
                VALUES (%s,%s,%s,%s,%s,%s) ON DUPLICATE KEY UPDATE receipt_hash=VALUES(receipt_hash)""",
                (wallet,summary["start_ms"],end,max(funding["received_ms"],ledger["received_ms"]),digest,raw))
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    return {**summary,"wallet":wallet,"receipt_sha256":digest}
