"""Opt-in bounded single-wallet Hyperliquid capture.

Run explicitly on an approved test/research database. No trading or Telegram.
A rolling window preserves first-seen fills; gaps/caps are not certified as
complete history. Never advance a completeness watermark on a capped page.
"""
import argparse
from contextlib import closing
import os
import json
import time
from wallet_tracker.hyperliquid_public import HyperliquidPublic,wallet_address,WINDOW_MS

def capture(wallet,client,store,now_ms):
    wallet=wallet_address(wallet)
    batch=client.fills(wallet,now_ms-WINDOW_MS,now_ms)
    positions=client.positions(wallet)
    saved=store(wallet,batch,positions)
    return {**saved,"provider":"hyperliquid","wallet":wallet,"scope":"main_perp_dex_only",
            "response_cap_reached":batch["response_cap_reached"],"excluded":batch["excluded"],
            "open_positions":len(positions["positions"]),"history_complete":False,
            "execution_authorized":False}

def main(argv=None):
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("--wallet",required=True)
    args=p.parse_args(argv)
    try:
        wallet=wallet_address(args.wallet)
    except ValueError as exc:
        p.error(str(exc))
    if os.getenv("HYPERLIQUID_WALLET_CAPTURE_ENABLED")!="1":
        p.error("Explicit HYPERLIQUID_WALLET_CAPTURE_ENABLED=1 required")
    from config import MYSQL_CONFIG
    from db.db import get_pool
    from db.hyperliquid_wallet_reads import store_wallet_read
    from wallet_tracker.monitor_hyperliquid import LOCK, owns_lock

    if MYSQL_CONFIG["database"] != "signal_bot_test":
        p.error("Capture requires MYSQL_DATABASE=signal_bot_test")
    with closing(get_pool().get_connection()) as conn:
        with closing(conn.cursor()) as cur:
            cur.execute("SELECT DATABASE()")
            if cur.fetchone()[0] != "signal_bot_test":
                p.error("Capture requires isolated signal_bot_test")
            cur.execute("SELECT GET_LOCK(%s,0)", (LOCK,))
            if cur.fetchone()[0] != 1:
                p.error("Another Hyperliquid test writer holds the collector lock")
        try:
            def persist(address,batch,positions):
                if not owns_lock(conn):
                    raise RuntimeError("Hyperliquid capture lock lost")
                return store_wallet_read(address,batch,positions,connection=conn)

            with closing(HyperliquidPublic()) as client:
                result=capture(wallet,client,persist,int(time.time()*1000))
                print(json.dumps(result,allow_nan=False))
        finally:
            with closing(conn.cursor()) as cur:
                cur.execute("SELECT RELEASE_LOCK(%s)", (LOCK,))
                cur.fetchone()

if __name__=="__main__":
    main()
