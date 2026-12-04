"""Explicit test-only Hyperliquid polling runner; default one cycle."""
import argparse
from contextlib import closing
import json
import os
import time

from wallet_tracker.hyperliquid_public import HyperliquidPublic
from wallet_tracker.hyperliquid_monitor import WeightedLimiter, selected_wallets, poll_cycle, POLL_SECONDS

LOCK="signal_bot_hyperliquid_test_monitor"

def owns_lock(conn):
    with closing(conn.cursor()) as cur:
        cur.execute("SELECT IS_USED_LOCK(%s), CONNECTION_ID()", (LOCK,))
        row=cur.fetchone()
    return bool(row and row[0] is not None and int(row[0])==int(row[1]))

def main(argv=None):
    p=argparse.ArgumentParser(description=__doc__)
    source=p.add_mutually_exclusive_group(required=True)
    source.add_argument("--wallet",action="append")
    source.add_argument("--selected",action="store_true",help="Use saved test wallet selection")
    p.add_argument("--loop",action="store_true")
    args=p.parse_args(argv)
    try:
        wallets=[] if args.selected else selected_wallets(args.wallet)
    except ValueError as exc:
        p.error(str(exc))
    if os.getenv("HYPERLIQUID_WALLET_CAPTURE_ENABLED")!="1":
        p.error("Explicit HYPERLIQUID_WALLET_CAPTURE_ENABLED=1 required")
    from db.db import get_pool,heartbeat
    from db.hyperliquid_wallet_reads import latest_wallet_read,store_wallet_read
    from db.hyperliquid_monitor_selection import read_selection
    from db.service_control import is_service_paused
    conn=get_pool().get_connection()
    client=None
    locked=False
    try:
        with closing(conn.cursor()) as cur:
            cur.execute("SELECT DATABASE()")
            if cur.fetchone()[0]!="signal_bot_test":
                p.error("Monitor requires isolated signal_bot_test")
            cur.execute("SELECT GET_LOCK(%s,0)",(LOCK,))
            locked=cur.fetchone()[0]==1
        if not locked:
            p.error("Hyperliquid test monitor already running")

        active_revision=None

        def check():
            if not owns_lock(conn):
                raise RuntimeError("Hyperliquid monitor lock lost")
            return (not is_service_paused("wallet_tracker",use_cache=False)
                    and (not args.selected or active_revision is None or read_selection(conn)["revision"]==active_revision))

        def wait(seconds):
            if not check():
                raise RuntimeError("Wallet tracker paused")
            time.sleep(seconds)

        class FencedLimiter(WeightedLimiter):
            def reserve(self,weight):
                if not check():
                    raise RuntimeError("Wallet tracker paused")
                super().reserve(weight)
                if not check():
                    raise RuntimeError("Wallet tracker paused")

        def persist(wallet,batch,positions):
            if not check():
                raise RuntimeError("Wallet tracker paused")
            # Write on the same session holding the advisory lock.
            return store_wallet_read(wallet,batch,positions,connection=conn)

        limiter=FencedLimiter(sleep=wait)
        client=HyperliquidPublic(limiter=limiter)
        while True:
            active_revision=None
            if args.selected:
                selection=read_selection(conn)
                active_revision=selection["revision"]
                wallets=selection["wallets"]
            if check() and wallets:
                results=poll_cycle(wallets,client,limiter,lambda w:latest_wallet_read(w,conn),
                                   persist,lambda:int(time.time()*1000),check)
                errors=sum(x.get("status") in ("unavailable","rate_limited") for x in results)
                heartbeat("hyperliquid_wallet_test",status="error" if errors else "ok",
                          detail=f"{len(results)} selected wallets attempted; {errors} unavailable")
                print(json.dumps(results,allow_nan=False),flush=True)
            else:
                heartbeat("hyperliquid_wallet_test",detail="Paused, selection changed, or no wallets selected")
            if not args.loop:
                return 0
            time.sleep(POLL_SECONDS)
    except KeyboardInterrupt:
        return 0
    finally:
        if client is not None:
            client.close()
        try:
            if locked:
                with closing(conn.cursor()) as cur:
                    cur.execute("SELECT RELEASE_LOCK(%s)",(LOCK,))
                    cur.fetchone()
        finally:
            conn.close()

if __name__=="__main__":
    raise SystemExit(main())
