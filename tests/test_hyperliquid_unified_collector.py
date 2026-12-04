import asyncio
from concurrent.futures import ThreadPoolExecutor
from contextlib import asynccontextmanager, closing
import json
from threading import Event
import time
from unittest.mock import AsyncMock, Mock
import uuid

import pytest

from wallet_tracker import collect_hyperliquid as collector_module
from wallet_tracker import hyperliquid_wallet_stream as stream_module
from wallet_tracker.collect_hyperliquid import Collector, CollectorArchive, CollectionChanged
from wallet_tracker.hyperliquid_public import WINDOW_MS, parse_fills

WALLET = "0x" + "ab" * 20
OTHER = "0x" + "cd" * 20


def fill(stamp, tid=1):
    return {"coin": "BTC", "tid": tid, "time": stamp, "hash": "0x" + "ab" * 32,
            "side": "B", "px": "80000", "sz": "0.1", "startPosition": "0", "closedPnl": "0",
            "fee": "0.1", "feeToken": "USDC", "dir": "Open Long"}


class Socket:
    def __init__(self, frames):
        self.frames = asyncio.Queue()
        for frame in frames:
            self.frames.put_nowait(json.dumps(frame))
        self.sent = []

    async def send(self, raw):
        self.sent.append(json.loads(raw))

    async def recv(self):
        return await self.frames.get()


def ack(wallet):
    return {"channel": "subscriptionResponse", "data": {"method": "subscribe",
            "subscription": {"type": "userFills", "user": wallet, "aggregateByTime": False}}}


def test_stream_routes_interleaved_snapshots_and_live_fills(monkeypatch):
    monkeypatch.setattr(stream_module, "PING_INTERVAL", 0.01)
    monkeypatch.setattr(stream_module, "PONG_TIMEOUT", 0.01)
    timestamp = int(time.time() * 1000) - 1000

    async def exercise():
        socket = Socket([
            ack(WALLET),
            {"channel": "userFills", "data": {"user": WALLET.upper().replace("0X", "0x"), "isSnapshot": True,
                                              "fills": [fill(timestamp), fill(timestamp - WINDOW_MS, 2)]}},
            ack(OTHER),
            {"channel": "userFills", "data": {"user": OTHER, "fills": [fill(timestamp, 3)]}},
        ])

        @asynccontextmanager
        async def connect(**options):
            assert options == {"ping_interval": None}
            yield socket

        persist, healthy = AsyncMock(), AsyncMock()
        with pytest.raises(TimeoutError, match="heartbeat"):
            await stream_module.stream_fills([WALLET, OTHER], persist, healthy, connect=connect)
        assert socket.sent == [ack(WALLET)["data"], ack(OTHER)["data"], {"method": "ping"}]
        assert [(call.args[0], [row["tid"] for row in call.args[1]])
                for call in persist.await_args_list] == [(WALLET, ["1"]), (OTHER, ["3"])]
        healthy.assert_awaited_once()

    asyncio.run(exercise())


def test_stream_rejects_unselected_wallet_and_future_event():
    now = int(time.time() * 1000)
    with pytest.raises(ValueError, match="Unexpected wallet"):
        stream_module.parse_stream_fills({"user": OTHER, "fills": [fill(now)]}, [WALLET], now)
    with pytest.raises(ValueError, match="outside requested window"):
        stream_module.parse_stream_fills({"user": WALLET, "fills": [fill(now + 1)]}, [WALLET], now)


def test_archive_refuses_write_when_paused(monkeypatch):
    connection = Mock()
    connection.cursor.return_value.fetchone.return_value = (0,)
    monkeypatch.setattr(collector_module, "owns_lock", Mock(return_value=True))
    write = Mock()
    with pytest.raises(CollectionChanged):
        CollectorArchive(connection).write(1, write)
    write.assert_not_called()
    connection.rollback.assert_called_once_with()


def test_unified_runner_archives_discovery_and_stream_while_rest_is_busy(monkeypatch):
    monkeypatch.setattr(collector_module, "CONTROL_SECONDS", 0.01)
    rest_started, finished_rest = Event(), Event()

    async def exercise(executor):
        selection = {"revision": 1, "wallets": [WALLET]}
        archive = Mock()
        archive.control.side_effect = lambda: (True, dict(selection))
        writes = []
        archive.write.side_effect = lambda revision, callback, *_: writes.append((revision, callback.__name__))
        subscribed, closed = asyncio.Queue(), asyncio.Queue()

        async def fake_stream(wallets, persist, healthy):
            subscribed.put_nowait(tuple(wallets))
            try:
                await persist(wallets[0], [{}], 1)
                await asyncio.Future()
            finally:
                closed.put_nowait(tuple(wallets))

        async def fake_sample(coin, seconds):
            assert (coin, seconds) == ("BTC", 5)
            return {"public_sample": True}

        monkeypatch.setattr(collector_module, "stream_fills", fake_stream)
        monkeypatch.setattr(collector_module, "sample", fake_sample)
        collector = Collector(archive, executor, ["BTC"], 5, "10000")
        collector.beat = AsyncMock()

        def reconcile(_):
            rest_started.set()
            assert finished_rest.wait(5)
            return "ok", "fake REST cycle"

        collector.reconcile = reconcile
        job = asyncio.create_task(collector.run())
        try:
            async with asyncio.timeout(3):
                assert await subscribed.get() == (WALLET,)
                while not rest_started.is_set() or len(writes) < 2:
                    await asyncio.sleep(0.01)
                assert set(writes) == {(None, "store_sample"), (1, "store_stream_fills")}
                selection.update(revision=2, wallets=[OTHER])
                assert await closed.get() == (WALLET,)
                assert await subscribed.get() == (OTHER,)
                while (2, "store_stream_fills") not in writes:
                    await asyncio.sleep(0.01)
        finally:
            finished_rest.set()
            job.cancel()
            with pytest.raises(asyncio.CancelledError):
                await job

    with ThreadPoolExecutor(max_workers=1) as executor:
        asyncio.run(exercise(executor))


def test_ledger_reconciliation_reuses_one_window_and_respects_cooldown(monkeypatch):
    from wallet_tracker.hyperliquid_public import HyperliquidRateLimited

    now = int(time.time() * 1000)
    archive = Mock()
    selection = {"revision": 1, "wallets": [WALLET]}
    archive.control.return_value = True, selection
    client = Mock()
    client.ledger.side_effect = [{}, HyperliquidRateLimited(180)]
    monkeypatch.setattr(collector_module, "HyperliquidPublic", Mock(return_value=client))
    monkeypatch.setattr(collector_module, "poll_cycle", Mock(return_value=[]))
    monkeypatch.setattr("db.hyperliquid_wallet_ledger.latest_ledger_window", Mock(return_value={
        "fills_start_ms": now - 600_000, "fills_end_ms": now - 300_000, "response_cap_reached": True,
    }))

    async def exercise(executor):
        collector = Collector(archive, executor, ["BTC"], 5, "10000")
        status, _ = await asyncio.to_thread(collector.reconcile, selection)
        assert status == "error"
        first, second = client.ledger.call_args_list
        assert first.args[:3] == second.args[:3]
        assert first.args[:2] == (WALLET, now - 900_000)
        assert first.args[-1] == "userFunding" and second.args[-1] == "userNonFundingLedgerUpdates"
        archive.write.assert_not_called()
        assert await asyncio.to_thread(collector.reconcile, selection) == ("error", "REST provider cooldown")
        assert client.ledger.call_count == 2

    with ThreadPoolExecutor(max_workers=1) as executor:
        asyncio.run(exercise(executor))


def test_mariadb_stream_and_rest_share_identity_without_moving_rest_window():
    from config import MYSQL_CONFIG
    from db.db import get_pool
    from db.hyperliquid_wallet_reads import latest_wallet_read, store_stream_fills, store_wallet_read

    if MYSQL_CONFIG["database"] != "signal_bot_test":
        pytest.skip("Requires isolated signal_bot_test")
    wallet = "0x" + uuid.uuid4().hex + "12345678"
    now = int(time.time() * 1000)
    batch = {**parse_fills([fill(now)], now - 1000, now), "received_ms": now + 1000,
             "start_ms": now - 1000, "end_ms": now}

    with closing(get_pool().get_connection()) as conn:
        archive = CollectorArchive(conn)
        archive.acquire()
        try:
            with closing(get_pool().get_connection()) as second:
                with pytest.raises(RuntimeError, match="holds the collector lock"):
                    CollectorArchive(second).acquire()
            _, selection = archive.control()
            with pytest.raises(CollectionChanged):
                archive.write(selection["revision"] + 1, store_stream_fills, conn, wallet, batch["fills"], now)
            archive.write(selection["revision"], store_stream_fills, conn, wallet, batch["fills"], now)
            assert latest_wallet_read(wallet, conn) is None
            store_wallet_read(wallet, batch, {"received_ms": now + 1000, "positions": []}, connection=conn)
            assert latest_wallet_read(wallet, conn)["fills_end_ms"] == now
            conflict = [{**batch["fills"][0], "price": "90000"}]
            with pytest.raises(ValueError, match="Conflicting stored fill"):
                archive.write(selection["revision"], store_stream_fills, conn, wallet, conflict, now + 2000)
            with closing(conn.cursor()) as cur:
                cur.execute("SELECT COUNT(*),MIN(received_ms) FROM hyperliquid_wallet_fills WHERE wallet=%s", (wallet,))
                assert cur.fetchone() == (1, now)
        finally:
            try:
                with closing(conn.cursor()) as cur:
                    cur.execute("DELETE FROM hyperliquid_wallet_reads WHERE wallet=%s", (wallet,))
                    cur.execute("DELETE FROM hyperliquid_wallet_fills WHERE wallet=%s", (wallet,))
                conn.commit()
            finally:
                archive.release()
