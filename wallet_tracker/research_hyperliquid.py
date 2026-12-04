"""Explicit public discovery and archived performance commands.

Discovery outputs candidates, never auto-adds wallets to a monitor.
No production database writes or wallet transactions.
"""
import argparse
import asyncio
import json
import os
import time
from wallet_tracker.hyperliquid_discovery import COINS,sample,summarize
from wallet_tracker.hyperliquid_public import wallet_address,decimal_value

def main(argv=None):
    p=argparse.ArgumentParser(description=__doc__)
    sub=p.add_subparsers(dest="command",required=True)
    d=sub.add_parser("discover")
    d.add_argument("--coin",choices=COINS,required=True)
    d.add_argument("--seconds",type=int,default=30,choices=range(5,46),metavar="5-45")
    d.add_argument("--min-notional",default="10000")
    d.add_argument("--limit",type=int,default=20,choices=range(1,51),metavar="1-50")
    q=sub.add_parser("performance")
    q.add_argument("--wallet",required=True)
    q.add_argument("--coin")
    q.add_argument("--days",type=int,default=7,choices=range(1,91),metavar="1-90")
    l=sub.add_parser("ledger")
    l.add_argument("--wallet",required=True)
    a=p.parse_args(argv)
    if a.command=="discover":
        if os.getenv("HYPERLIQUID_WALLET_CAPTURE_ENABLED")!="1":
            p.error("Explicit HYPERLIQUID_WALLET_CAPTURE_ENABLED=1 required")
        decimal_value(a.min_notional,True)
        observation=asyncio.run(sample(a.coin,a.seconds))
        result=summarize(observation.pop("trades"),a.coin,a.min_notional,a.limit)
        result.update(observation)
    elif a.command=="ledger":
        result=capture_ledger(a.wallet,p)
    else:
        from db.db import get_pool,_owned_cursor
        from db.hyperliquid_wallet_reads import wallet_performance
        wallet=wallet_address(a.wallet)
        with _owned_cursor(get_pool().get_connection()) as cur:
            cur.execute("SELECT DATABASE()")
            if cur.fetchone()[0]!="signal_bot_test":
                p.error("Performance review requires isolated signal_bot_test")
        end=int(time.time()*1000)
        result=wallet_performance(wallet,end-a.days*86400000,end,a.coin)
    print(json.dumps(result,allow_nan=False,indent=2))

def capture_ledger(wallet,parser):
    from contextlib import closing
    from db.db import get_pool
    from db.service_control import is_service_paused
    from db.hyperliquid_wallet_ledger import store_ledger_read
    from wallet_tracker.hyperliquid_public import HyperliquidPublic,WINDOW_MS
    from wallet_tracker.hyperliquid_monitor import WeightedLimiter
    from wallet_tracker.monitor_hyperliquid import LOCK,owns_lock
    wallet=wallet_address(wallet)
    if os.getenv("HYPERLIQUID_WALLET_CAPTURE_ENABLED")!="1":
        parser.error("Explicit HYPERLIQUID_WALLET_CAPTURE_ENABLED=1 required")
    conn=get_pool().get_connection()
    locked=False
    client=None
    try:
        with closing(conn.cursor()) as cur:
            cur.execute("SELECT DATABASE()")
            if cur.fetchone()[0]!="signal_bot_test":
                parser.error("Ledger capture requires isolated signal_bot_test")
            cur.execute("SELECT GET_LOCK(%s,0)",(LOCK,))
            locked=cur.fetchone()[0]==1
        if not locked:
            parser.error("Stop the test monitor before ledger capture")
        def check():
            if not owns_lock(conn) or is_service_paused("wallet_tracker",use_cache=False):
                raise RuntimeError("Wallet capture paused or lock lost")
        check()
        client=HyperliquidPublic(limiter=WeightedLimiter())
        end=int(time.time()*1000)
        funding=client.ledger(wallet,end-WINDOW_MS,end,"userFunding")
        check()
        ledger=client.ledger(wallet,end-WINDOW_MS,end,"userNonFundingLedgerUpdates")
        check()
        return store_ledger_read(conn,wallet,funding,ledger)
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
    main()
