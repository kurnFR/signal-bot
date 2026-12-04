"""Opt-in bounded single-wallet Hyperliquid capture.

Run explicitly on an approved test/research database. No trading or Telegram.
A rolling window preserves first-seen fills; gaps/caps are not certified as
complete history. Never advance a completeness watermark on a capped page.
"""
import argparse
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
    from db.db import get_pool,_owned_cursor
    from db.hyperliquid_wallet_reads import store_wallet_read
    # Initial acceptance tool is restricted to the existing isolated test DB.
    conn=get_pool().get_connection()
    with _owned_cursor(conn) as cur:
        cur.execute("SELECT DATABASE()")
        if cur.fetchone()[0]!="signal_bot_test":
            p.error("Capture requires isolated signal_bot_test")
    client=HyperliquidPublic()
    try:
        print(json.dumps(capture(wallet,client,store_wallet_read,int(time.time()*1000)),allow_nan=False))
    finally:
        client.close()

if __name__=="__main__":
    main()
