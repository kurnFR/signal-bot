"""Public selected-wallet fills, including recent reconnect snapshots."""
import asyncio
import json
import time

from wallet_tracker.hyperliquid_monitor import selected_wallets
from wallet_tracker.hyperliquid_public import (
    MAX_FILLS, WINDOW_MS, connect_websocket, integer, parse_fills, wallet_address,
)

ACK_TIMEOUT = 10
PING_INTERVAL = 25
PONG_TIMEOUT = 10


def parse_stream_fills(data, wallets, received_ms):
    if not isinstance(data, dict):
        raise ValueError("Invalid user fills frame")
    wallet = wallet_address(data.get("user"))
    if wallet not in wallets:
        raise ValueError("Unexpected wallet in user fills frame")
    fills = data.get("fills")
    snapshot = data.get("isSnapshot", False)
    if type(snapshot) is not bool or not isinstance(fills, list) or len(fills) > MAX_FILLS:
        raise ValueError("Invalid user fills batch")

    start_ms = received_ms - WINDOW_MS
    if snapshot:
        # Initial snapshots can include fills outside our bounded REST scope.
        fills = [fill for fill in fills if integer(fill["time"], 2**63-1) >= start_ms]
    return wallet, parse_fills(fills, start_ms, received_ms)["fills"]


async def stream_fills(wallets, on_fills, on_healthy, *, connect=connect_websocket):
    """Run one connection. The caller owns resubscription and recovery policy."""
    wallets = selected_wallets(wallets)
    pending = set(wallets)
    clock = asyncio.get_running_loop().time
    async with connect(ping_interval=None) as ws:
        async with asyncio.timeout(ACK_TIMEOUT):
            for wallet in wallets:
                subscription = {"type": "userFills", "user": wallet, "aggregateByTime": False}
                await ws.send(json.dumps({"method": "subscribe", "subscription": subscription}))
        now = clock()
        ack_by = now + ACK_TIMEOUT
        ping_at = now + PING_INTERVAL
        pong_by = None

        while True:
            now = clock()
            if pending and now >= ack_by:
                raise TimeoutError("User fills subscription acknowledgement timed out")
            if pong_by is not None and now >= pong_by:
                raise TimeoutError("User fills heartbeat timed out")
            if pong_by is None and now >= ping_at:
                await asyncio.wait_for(ws.send(json.dumps({"method": "ping"})), PONG_TIMEOUT)
                pong_by = clock() + PONG_TIMEOUT

            deadline = pong_by if pong_by is not None else ping_at
            if pending:
                deadline = min(deadline, ack_by)
            try:
                raw = await asyncio.wait_for(ws.recv(), max(0.001, deadline - clock()))
            except asyncio.TimeoutError:
                continue
            received_ms = int(time.time() * 1000)
            frame = json.loads(raw)
            if not isinstance(frame, dict):
                raise ValueError("Invalid user fills stream frame")
            channel = frame.get("channel")
            data = frame.get("data")
            if channel == "subscriptionResponse":
                subscription = data.get("subscription") if isinstance(data, dict) else None
                if not isinstance(subscription, dict):
                    raise ValueError("Invalid user fills acknowledgement")
                wallet = wallet_address(subscription.get("user"))
                if (data.get("method") != "subscribe" or subscription.get("type") != "userFills"
                        or subscription.get("aggregateByTime", False) is not False or wallet not in pending):
                    raise ValueError("Unexpected user fills acknowledgement")
                pending.remove(wallet)
                if not pending:
                    await on_healthy()
            elif channel == "userFills":
                wallet, fills = parse_stream_fills(data, wallets, received_ms)
                if fills:
                    await on_fills(wallet, fills, received_ms)
            elif channel == "pong" and pong_by is not None:
                pong_by = None
                ping_at = clock() + PING_INTERVAL
                if not pending:
                    await on_healthy()
            else:
                raise ValueError("Unexpected user fills stream frame")
