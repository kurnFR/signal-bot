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
    a=p.parse_args(argv)
    if a.command=="discover":
        if os.getenv("HYPERLIQUID_WALLET_CAPTURE_ENABLED")!="1":
            p.error("Explicit HYPERLIQUID_WALLET_CAPTURE_ENABLED=1 required")
        decimal_value(a.min_notional,True)
        observation=asyncio.run(sample(a.coin,a.seconds))
        result=summarize(observation.pop("trades"),a.coin,a.min_notional,a.limit)
        result.update(observation)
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

if __name__=="__main__":
    main()
