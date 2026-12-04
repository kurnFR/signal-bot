"""Bounded public trade sample. Activity discovery, not profitability or identity."""
from decimal import Decimal, localcontext
import time
import json
import asyncio
from wallet_tracker.hyperliquid_public import wallet_address, decimal_value, integer, HASH

COINS=("BTC","ETH","SOL")
MAX_TRADES=2000
URL="wss://api.hyperliquid.xyz/ws"

def parse_trades(frame, coin, received_ms):
    if coin not in COINS or not isinstance(frame,dict) or frame.get("channel")!="trades":
        raise ValueError("Invalid public trade frame")
    data=frame.get("data")
    if not isinstance(data,list) or len(data)>MAX_TRADES:
        raise ValueError("Invalid trade batch")
    result=[]
    for t in data:
        if not isinstance(t,dict) or t.get("coin")!=coin:
            raise ValueError("Unexpected trade asset")
        stamp=integer(t["time"],2**63-1)
        if not received_ms-120000<=stamp<=received_ms:
            raise ValueError("Stale or future trade")
        tid=integer(t["tid"],2**50-1)
        if not isinstance(t.get("hash"),str) or not HASH.fullmatch(t["hash"]):
            raise ValueError("Invalid trade hash")
        users=t.get("users")
        if not isinstance(users,list) or len(users)!=2:
            raise ValueError("Missing public trade participants")
        result.append({"coin":coin,"event_ms":stamp,"tid":str(tid),"hash":t["hash"].lower(),
                       "price":decimal_value(t["px"],True),"size":decimal_value(t["sz"],True),
                       "buyer":wallet_address(users[0]),"seller":wallet_address(users[1])})
    return result

def summarize(trades, coin, minimum_notional="10000", limit=20):
    if coin not in COINS or type(limit) is not int or not 1<=limit<=50 or len(trades)>MAX_TRADES:
        raise ValueError("Invalid discovery scope")
    minimum=Decimal(decimal_value(minimum_notional,True))
    seen={}
    wallets={}
    with localcontext() as ctx:
        ctx.prec=90
        for t in trades:
            if t["coin"]!=coin:
                raise ValueError("Mixed discovery assets")
            key=(t["event_ms"],coin,t["tid"])
            if key in seen:
                if seen[key]!=t:
                    raise ValueError("Conflicting public trade identity")
                continue
            seen[key]=t
            notional=Decimal(t["price"])*Decimal(t["size"])
            if notional<minimum:
                continue
            for wallet in set((t["buyer"],t["seller"])):
                group=wallets.setdefault(wallet,{"count":0,"notional":Decimal(0)})
                group["count"]+=1
                group["notional"]+=notional
        ranked=sorted(wallets.items(),key=lambda x:(-x[1]["notional"],x[0]))
        return {"coin":coin,"observed_unique_trades":len(seen),"eligible_wallets":len(ranked),
                "minimum_trade_notional_usdc":str(minimum),"candidate_limit":limit,"sample_truncated":len(ranked)>limit,
                "ranking_basis":"observed_trade_activity_only","coverage_complete":False,
                "profitability_established":False,"execution_authorized":False,
                "wallets":[{"wallet":w,"observed_trade_count":v["count"],
                            "observed_notional_usdc":format(v["notional"],"f")} for w,v in ranked[:limit]]}

async def sample(coin, seconds=30, connect=None):
    if coin not in COINS or type(seconds) is not int or not 5<=seconds<=45:
        raise ValueError("Invalid sample bounds")
    if connect is None:
        from websockets.legacy.client import Connect
        class NoRedirect(Connect):
            def handle_redirect(self,uri):
                raise ValueError("WebSocket redirect refused")
        connect=NoRedirect
    sub={"method":"subscribe","subscription":{"type":"trades","coin":coin}}
    trades=[]
    capped=False
    async with connect(URL,open_timeout=10,close_timeout=5,max_size=1024*1024,
                       max_queue=16,ping_interval=20,ping_timeout=10) as ws:
        await ws.send(json.dumps(sub))
        ack=json.loads(await asyncio.wait_for(ws.recv(),timeout=10))
        if ack.get("channel")!="subscriptionResponse" or ack.get("data")!=sub:
            raise ValueError("Unexpected subscription acknowledgement")
        start_ms=int(time.time()*1000)
        deadline=time.monotonic()+seconds
        while time.monotonic()<deadline:
            try:
                raw=await asyncio.wait_for(ws.recv(),timeout=max(.001,deadline-time.monotonic()))
            except asyncio.TimeoutError:
                break
            frame=json.loads(raw)
            if frame.get("channel")!="trades":
                raise ValueError("Unexpected trade stream frame")
            rows=parse_trades(frame,coin,int(time.time()*1000))
            # Ignore pre-sample observations. No claim that stream is complete.
            rows=[t for t in rows if t["event_ms"]>=start_ms]
            remaining=MAX_TRADES-len(trades)
            trades.extend(rows[:remaining])
            if len(trades)>=MAX_TRADES:
                capped=True
                break
        return {"started_ms":start_ms,"ended_ms":int(time.time()*1000),
                "trade_cap_reached":capped,"trades":trades}
