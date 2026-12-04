"""Run public discovery and selected-wallet collection on signal_bot_test."""
import argparse
import asyncio
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing, suppress
import logging
import os
from threading import Event
import time

from websockets.exceptions import WebSocketException

from wallet_tracker.hyperliquid_discovery import COINS, sample
from wallet_tracker.hyperliquid_ledger import KINDS
from wallet_tracker.hyperliquid_monitor import POLL_SECONDS, WeightedLimiter, next_window, poll_cycle
from wallet_tracker.hyperliquid_public import HyperliquidPublic, HyperliquidRateLimited, decimal_value
from wallet_tracker.hyperliquid_wallet_stream import stream_fills
from wallet_tracker.monitor_hyperliquid import LOCK, owns_lock

CONTROL_SECONDS = 5
LEDGER_SECONDS = 15 * 60
LOG = logging.getLogger(__name__)


class CollectionChanged(RuntimeError):
    """The operator paused collection or changed the wallet selection."""


class CollectorArchive:
    def __init__(self, connection):
        self.connection = connection

    def acquire(self):
        with closing(self.connection.cursor()) as cur:
            cur.execute("SELECT DATABASE()")
            if cur.fetchone()[0] != "signal_bot_test":
                raise PermissionError("Collector requires isolated signal_bot_test")
            cur.execute("SELECT GET_LOCK(%s,0)", (LOCK,))
            if cur.fetchone()[0] != 1:
                raise RuntimeError("Another Hyperliquid test writer holds the collector lock")

    def release(self):
        with closing(self.connection.cursor()) as cur:
            cur.execute("SELECT RELEASE_LOCK(%s)", (LOCK,))
            cur.fetchone()

    def _enabled(self, *, for_update=False):
        if not owns_lock(self.connection):
            raise RuntimeError("Hyperliquid collector lock lost")
        with closing(self.connection.cursor()) as cur:
            query = "SELECT enabled FROM service_control WHERE service=%s"
            cur.execute(query + (" FOR UPDATE" if for_update else ""), ("wallet_tracker",))
            row = cur.fetchone()
        return row is None or bool(row[0])

    def control(self):
        from db.hyperliquid_monitor_selection import read_selection

        try:
            enabled = self._enabled()
            return enabled, read_selection(self.connection)
        except Exception:
            self.connection.rollback()
            raise

    def write(self, revision, callback, *args, **kwargs):
        try:
            if not self._enabled(for_update=True):
                raise CollectionChanged()
            if revision is not None:
                # Serialize the archive commit with an explicit selection save.
                with closing(self.connection.cursor()) as cur:
                    cur.execute("SELECT revision FROM hyperliquid_monitor_selection WHERE id=1 FOR UPDATE")
                    if cur.fetchone() != (revision,):
                        raise CollectionChanged()
            return callback(*args, **kwargs)
        except Exception:
            self.connection.rollback()
            raise


class Collector:
    def __init__(self, archive, executor, coins, seconds, min_notional):
        self.archive = archive
        self.executor = executor
        self.coins = coins
        self.seconds = seconds
        self.min_notional = min_notional
        self.stop = Event()
        self.rest_wakeup = asyncio.Event()
        self.ledger_due = {}
        self.request_revision = None
        self.limiter = WeightedLimiter(sleep=self.wait_for_budget)

    async def db(self, callback, *args):
        return await asyncio.wrap_future(self.executor.submit(callback, *args))

    def check_rest(self):
        if self.stop.is_set():
            raise CollectionChanged()
        enabled, selection = self.executor.submit(self.archive.control).result()
        return enabled and selection["revision"] == self.request_revision

    def wait_for_budget(self, seconds):
        self.stop.wait(seconds)
        if not self.check_rest():
            raise CollectionChanged()

    def reserve(self, weight):
        # HyperliquidPublic calls this just before each provider request.
        self.limiter.reserve(weight)
        if not self.check_rest():
            raise CollectionChanged()

    def reconcile(self, selection):
        from db.hyperliquid_wallet_ledger import latest_ledger_window, store_ledger_read
        from db.hyperliquid_wallet_reads import latest_wallet_read, store_wallet_read

        self.request_revision = revision = selection["revision"]
        wallets = selection["wallets"]
        conn = self.archive.connection
        self.ledger_due = {wallet: self.ledger_due.get(wallet, 0) for wallet in wallets}

        def previous(wallet):
            return self.executor.submit(latest_wallet_read, wallet, conn).result()

        def store(wallet, batch, positions):
            return self.executor.submit(self.archive.write, revision, store_wallet_read,
                                        wallet, batch, positions, connection=conn).result()

        def now_ms():
            return int(time.time() * 1000)

        if time.monotonic() < self.limiter.cooldown_until:
            return "error", "REST provider cooldown"

        with closing(HyperliquidPublic(limiter=self)) as client:
            results = poll_cycle(wallets, client, self.limiter, previous, store, now_ms, self.check_rest)
            errors = sum(row.get("status") in ("unavailable", "rate_limited") for row in results)
            if time.monotonic() < self.limiter.cooldown_until:
                return "error", "REST provider rate limited during wallet reconciliation"
            ledger_saved, ledger_errors = 0, 0
            for wallet in wallets:
                if not self.check_rest():
                    break
                if time.monotonic() < self.ledger_due[wallet]:
                    continue
                try:
                    prior = self.executor.submit(latest_ledger_window, conn, wallet).result()
                    window = next_window(now_ms(), prior)
                    receipts = []
                    for kind in KINDS:
                        receipt = client.ledger(wallet, window["start_ms"], window["end_ms"], kind)
                        receipts.append({**receipt, "prior_gap_ms": window["prior_gap_ms"],
                                         "previous_capped": window["previous_capped"]})
                    self.executor.submit(self.archive.write, revision, store_ledger_read,
                                         conn, wallet, *receipts).result()
                    self.ledger_due[wallet] = time.monotonic() + LEDGER_SECONDS
                    ledger_saved += 1
                except CollectionChanged:
                    break
                except HyperliquidRateLimited as exc:
                    self.limiter.defer(exc.retry_after)
                    ledger_errors += 1
                    break
                except Exception as exc:
                    LOG.warning("Ledger observation failed: %s", type(exc).__name__)
                    ledger_errors += 1
        return ("error" if errors or ledger_errors else "ok",
                f"{len(results)} wallet reads attempted, {errors} unavailable, "
                f"{ledger_saved} ledger receipts, {ledger_errors} ledger errors")

    async def beat(self, name, status, detail):
        from db.db import heartbeat

        await self.db(heartbeat, name, status, detail)

    async def rest_loop(self):
        while True:
            started = time.monotonic()
            self.rest_wakeup.clear()
            enabled, selection = await self.db(self.archive.control)
            if enabled and selection["wallets"]:
                job = asyncio.create_task(asyncio.to_thread(self.reconcile, selection))
                try:
                    status, detail = await asyncio.shield(job)
                except asyncio.CancelledError:
                    self.stop.set()
                    with suppress(CollectionChanged):
                        await job
                    raise
            else:
                status, detail = "ok", "Paused or no wallets selected"
                self.ledger_due.clear()
            await self.beat("hyperliquid_wallet_test", status, detail)
            with suppress(TimeoutError):
                await asyncio.wait_for(self.rest_wakeup.wait(), max(0, POLL_SECONDS - (time.monotonic() - started)))

    async def discovery_loop(self):
        from db.hyperliquid_discovery import store_sample

        while True:
            started = time.monotonic()
            saved, errors = 0, 0
            for coin in self.coins:
                enabled, _ = await self.db(self.archive.control)
                if not enabled:
                    break
                try:
                    observation = await sample(coin, self.seconds)
                    await self.db(self.archive.write, None, store_sample, self.archive.connection,
                                  coin, observation, self.min_notional)
                    saved += 1
                except CollectionChanged:
                    break
                except (OSError, ValueError, KeyError, TypeError, WebSocketException) as exc:
                    LOG.warning("%s discovery failed: %s", coin, type(exc).__name__)
                    errors += 1
            await self.beat("hyperliquid_discovery_test", "error" if errors else "ok",
                            f"Archived {saved} discovery samples, {errors} unavailable")
            await asyncio.sleep(max(0, POLL_SECONDS - (time.monotonic() - started)))

    async def watch_wallets(self, selection):
        from db.hyperliquid_wallet_reads import store_stream_fills

        async def persist(wallet, fills, received_ms):
            await self.db(self.archive.write, selection["revision"], store_stream_fills,
                          self.archive.connection, wallet, fills, received_ms)

        async def healthy():
            await self.beat("hyperliquid_wallet_stream_test", "ok",
                            f"Subscribed to {len(selection['wallets'])} selected wallets")

        delay = 2
        while True:
            started = time.monotonic()
            try:
                await stream_fills(selection["wallets"], persist, healthy)
            except CollectionChanged:
                return
            except (OSError, ValueError, KeyError, TypeError, WebSocketException) as exc:
                await self.beat("hyperliquid_wallet_stream_test", "error",
                                f"Reconnecting after {type(exc).__name__}")
            if time.monotonic() - started >= 60:
                delay = 2
            await asyncio.sleep(delay)
            delay = min(delay * 2, 60)

    async def manage_stream(self, tasks):
        active = None
        current = None
        idle_beat_at = 0
        while True:
            enabled, selection = await self.db(self.archive.control)
            control = (enabled, selection["revision"])
            if control != current:
                if current is not None:
                    self.rest_wakeup.set()
                current = control
                if active is not None:
                    active.cancel()
                    await asyncio.gather(active, return_exceptions=True)
                active = None
                idle_beat_at = 0
            if enabled and selection["wallets"] and (active is None or active.done()):
                active = tasks.create_task(self.watch_wallets(selection))
            elif active is None and time.monotonic() >= idle_beat_at:
                await self.beat("hyperliquid_wallet_stream_test", "ok", "Paused or no wallets selected")
                idle_beat_at = time.monotonic() + 60
            await asyncio.sleep(CONTROL_SECONDS)

    async def run(self):
        async with asyncio.TaskGroup() as tasks:
            tasks.create_task(self.manage_stream(tasks))
            tasks.create_task(self.rest_loop())
            tasks.create_task(self.discovery_loop())


async def run_collector(args):
    from db.db import get_pool

    with ThreadPoolExecutor(max_workers=1, thread_name_prefix="hyperliquid-archive") as executor:
        loop = asyncio.get_running_loop()
        connection = await loop.run_in_executor(executor, lambda: get_pool().get_connection())
        archive = CollectorArchive(connection)
        collector = Collector(archive, executor, args.coin or COINS, args.seconds, args.min_notional)
        try:
            await collector.db(archive.acquire)
            try:
                await collector.run()
            finally:
                await collector.db(archive.release)
        finally:
            await collector.db(connection.close)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--coin", choices=COINS, action="append", help="Limit discovery to this asset (repeatable)")
    parser.add_argument("--seconds", type=int, choices=range(5, 46), default=30, metavar="5-45")
    parser.add_argument("--min-notional", default="10000")
    args = parser.parse_args(argv)
    try:
        args.min_notional = decimal_value(args.min_notional, True)
    except ValueError as exc:
        parser.error(str(exc))
    if args.coin and len(set(args.coin)) != len(args.coin):
        parser.error("Duplicate discovery coin")
    if os.getenv("HYPERLIQUID_WALLET_CAPTURE_ENABLED") != "1":
        parser.error("Explicit HYPERLIQUID_WALLET_CAPTURE_ENABLED=1 required")

    from config import MYSQL_CONFIG

    if MYSQL_CONFIG["database"] != "signal_bot_test":
        parser.error("Collector requires MYSQL_DATABASE=signal_bot_test")
    logging.basicConfig(level=logging.INFO)
    try:
        asyncio.run(run_collector(args))
    except KeyboardInterrupt:
        pass
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
