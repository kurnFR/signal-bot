"""Default-disabled Whale Alert subscription, read-only and credential redacted."""
import asyncio
import json
import logging
import os
import time
from decimal import Decimal
from urllib.parse import urlencode
from websockets.legacy.client import Connect
from collectors.news_whale_protocol import parse_alert

FLAG="NEWS_WHALE_ALERT_ENABLED"
KEY="WHALE_ALERT_API_KEY"
URL="wss://leviathan.whale-alert.io/ws"
SUB={"type":"subscribe_alerts","id":"signal-bot-native-whale-v1",
     "blockchains":["bitcoin","ethereum"],"symbols":["btc","eth"],
     "tx_types":["transfer"],"min_value_usd":1000000}
logger=logging.getLogger(__name__)

class NoRedirectConnect(Connect):
    """The pinned websockets legacy client must not redirect a credential URL."""
    def handle_redirect(self, uri):
        raise ValueError("Whale Alert redirect refused")


async def collect(key):
    from db.db import heartbeat
    from db.service_control import is_service_paused
    from db.news_whale_observations import store_whale_observation
    # Provider requires query authentication; suppress transport URL logging.
    transport_logger=logging.getLogger("news_whale_transport")
    transport_logger.disabled=True
    async with NoRedirectConnect(URL+"?"+urlencode({"api_key":key}),
                                  logger=transport_logger,open_timeout=10,close_timeout=5,
                                  max_size=512*1024,max_queue=16,ping_interval=20,ping_timeout=10) as ws:
        await ws.send(json.dumps(SUB))
        ack=json.loads(await asyncio.wait_for(ws.recv(),timeout=10))
        if (not isinstance(ack,dict) or ack.get("type")!="subscribed_alerts"
                or not isinstance(ack.get("id"),str) or not ack["id"]
                or set(ack.get("blockchains",[]))!=set(SUB["blockchains"])
                or {str(s).lower() for s in ack.get("symbols",[])}!=set(SUB["symbols"])
                or ack.get("tx_types")!=SUB["tx_types"]
                or ack.get("min_value_usd")!=SUB["min_value_usd"]):
            raise ValueError("Subscription acknowledgement mismatch")
        channel_id=ack["id"]
        next_beat=0
        count=0
        while True:
            now=time.monotonic()
            if now>=next_beat:
                if os.getenv(FLAG,"").strip()!="1" or is_service_paused("news_ai",use_cache=False):
                    return
                heartbeat("news_whale_alert",detail=f"Subscribed; {count} accepted alerts; coverage unknown")
                next_beat=now+30
            try:
                raw=await asyncio.wait_for(ws.recv(),timeout=5)
            except asyncio.TimeoutError:
                continue
            stamp=int(time.time()*1000)
            message=json.loads(raw,parse_float=Decimal)
            row=parse_alert(message,channel_id,stamp)
            if row is not None:
                await asyncio.to_thread(store_whale_observation,row)
                count+=1

def run():
    from db.db import heartbeat
    from db.service_control import pause_gate
    delay=30
    while True:
        if pause_gate("news_ai","news_whale_alert",60):
            continue
        key=os.getenv(KEY,"").strip()
        if os.getenv(FLAG,"").strip()!="1" or not key:
            heartbeat("news_whale_alert",detail="Whale collection disabled or credentials missing")
            time.sleep(60)
            continue
        try:
            asyncio.run(collect(key))
            delay=30
        except Exception as exc:
            # The authentication URL may be included in exception details.
            logger.warning("Whale Alert stream unavailable (%s)",type(exc).__name__)
            heartbeat("news_whale_alert",status="error",detail=type(exc).__name__)
        time.sleep(delay)
        delay=min(delay*2,300)
