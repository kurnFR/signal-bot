"""Explicit isolated discovery worker; shares test monitor lock, no auto-enrollment."""
import argparse
import asyncio
from contextlib import closing
import json
import os
import time
from wallet_tracker.hyperliquid_discovery import COINS,sample
from wallet_tracker.hyperliquid_public import decimal_value
from wallet_tracker.monitor_hyperliquid import LOCK,owns_lock

def main(argv=None):
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("--coin",choices=COINS,required=True)
    p.add_argument("--seconds",type=int,choices=range(5,46),default=30,metavar="5-45")
    p.add_argument("--min-notional",default="10000")
    p.add_argument("--loop",action="store_true")
    args=p.parse_args(argv)
    decimal_value(args.min_notional,True)
    if os.getenv("HYPERLIQUID_WALLET_CAPTURE_ENABLED")!="1":
        p.error("Explicit HYPERLIQUID_WALLET_CAPTURE_ENABLED=1 required")
    from db.db import get_pool,heartbeat
    from db.service_control import is_service_paused
    from db.hyperliquid_discovery import store_sample
    conn=get_pool().get_connection()
    locked=False
    try:
        with closing(conn.cursor()) as cur:
            cur.execute("SELECT DATABASE()")
            if cur.fetchone()[0]!="signal_bot_test":
                p.error("Discovery capture requires isolated signal_bot_test")
            cur.execute("SELECT GET_LOCK(%s,0)",(LOCK,))
            locked=cur.fetchone()[0]==1
        if not locked:
            p.error("Stop other Hyperliquid test monitor/ledger workers first")
        def check():
            if not owns_lock(conn):
                raise RuntimeError("Discovery lock lost")
            return not is_service_paused("wallet_tracker",use_cache=False)
        while True:
            if check():
                try:
                    observation=asyncio.run(sample(args.coin,args.seconds))
                    if check():
                        result=store_sample(conn,args.coin,observation,args.min_notional)
                        print(json.dumps(result,allow_nan=False),flush=True)
                        heartbeat("hyperliquid_discovery_test",detail="Archived public trade sample")
                except Exception as exc:
                    heartbeat("hyperliquid_discovery_test",status="error",detail=type(exc).__name__)
                    if not args.loop:
                        return 1
            else:
                heartbeat("hyperliquid_discovery_test",detail="Paused by wallet tracker control")
            if not args.loop:
                return 0
            # No immediate reconnect storm. One subscription per five minutes.
            time.sleep(300)
    except KeyboardInterrupt:
        return 0
    finally:
        try:
            if locked:
                with closing(conn.cursor()) as cur:
                    cur.execute("SELECT RELEASE_LOCK(%s)",(LOCK,))
                    cur.fetchone()
        finally:
            conn.close()

if __name__=="__main__":
    raise SystemExit(main())
