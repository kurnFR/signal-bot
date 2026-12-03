"""Optional public read-only Bybit liquidation stream; no exchange credentials."""
import asyncio
import json
import logging
import os
import time
import websockets

from collectors.bybit_liquidation_protocol import SYMBOLS, MAX_FRAME, parse_frame

URL = "wss://stream.bybit.com/v5/public/linear"
FLAG = "NEWS_BYBIT_LIQUIDATIONS_ENABLED"
logger = logging.getLogger(__name__)

async def collect():
    from db.news_liquidations import store_liquidation_observations
    from db.db import heartbeat
    from db.service_control import is_service_paused
    async with websockets.connect(URL, open_timeout=10, close_timeout=5,
                                  max_size=MAX_FRAME, max_queue=16,
                                  ping_interval=20, ping_timeout=10) as ws:
        topics = ["allLiquidation."+symbol for symbol in SYMBOLS]
        await ws.send(json.dumps({"op":"subscribe","req_id":"news-liquidations","args":topics}))
        # An acknowledgement is required before accepting observations.
        ack = json.loads(await asyncio.wait_for(ws.recv(), timeout=10))
        if (not isinstance(ack,dict) or ack.get("op")!="subscribe"
                or ack.get("req_id")!="news-liquidations" or ack.get("success") is not True):
            raise ValueError("Bybit subscription not acknowledged")
        next_ping = time.monotonic()
        last_pong = time.monotonic()
        next_beat = time.monotonic()
        received = 0
        while True:
            now = time.monotonic()
            if now-last_pong > 50:
                raise TimeoutError("Bybit application heartbeat expired")
            if now >= next_ping:
                await ws.send(json.dumps({"op":"ping"}))
                next_ping = now+20
            if now >= next_beat:
                if os.getenv(FLAG, "").strip() != "1" or is_service_paused("news_ai", use_cache=False):
                    return
                heartbeat("news_bybit_liquidations",detail=f"Subscribed; {received} observed records this session; coverage unknown")
                next_beat = now+30
            try:
                raw = await asyncio.wait_for(ws.recv(),timeout=5)
            except asyncio.TimeoutError:
                continue
            stamp = int(time.time()*1000)
            message = json.loads(raw)
            if not isinstance(message,dict):
                raise ValueError("Unexpected WebSocket message")
            if message.get("op")=="pong" or (message.get("op")=="ping" and message.get("ret_msg")=="pong" and message.get("success") is True):
                last_pong = time.monotonic()
                continue
            rows = parse_frame(message,stamp)
            await asyncio.to_thread(store_liquidation_observations,rows)
            received += len(rows)

def run():
    from db.db import heartbeat
    from db.service_control import pause_gate
    delay = 5
    while True:
        if pause_gate("news_ai","news_bybit_liquidations",60):
            continue
        if os.getenv(FLAG,"").strip()!="1":
            heartbeat("news_bybit_liquidations",detail="Public liquidation collection disabled")
            time.sleep(60)
            continue
        try:
            asyncio.run(collect())
            delay = 5
        except Exception as exc:
            logger.warning("Public liquidation stream unavailable (%s)",type(exc).__name__)
            heartbeat("news_bybit_liquidations",status="error",detail=type(exc).__name__)
        time.sleep(delay)
        delay = min(delay*2,300)
