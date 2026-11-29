"""Queue one Paper Trading performance report per hour, without a strategy worker."""

import logging
import os
import time

from db.db import heartbeat
from db.service_control import pause_gate
from notifications.telegram_notifier import is_telegram_delivery_authorized
from paper.outbox_store import OutboxConfig, OutboxStore, get_outbox_enqueue_gate_status
from paper.paper_report import format_paper_report

logger = logging.getLogger(__name__)

GATE_BACKOFF_SECONDS = 600


def queue_current_hour(database: OutboxStore, now: float) -> bool:
    """Use a durable hourly key so supervisor restarts cannot duplicate reports."""
    if not is_telegram_delivery_authorized():
        return False
    hour = int(now) // 3600
    return database.enqueue_telegram_outbox_event(
        event_key=f"paper-performance:{hour}",
        event_type="operational",
        payload={"text": format_paper_report()},
        deduplicate=True,
    )


class PaperReportScheduler:
    """Stateful hourly report scheduler with gate-rejection backoff and deduplicated logging."""

    def __init__(self, backoff_seconds: int = GATE_BACKOFF_SECONDS):
        self.backoff_seconds = backoff_seconds
        self.last_hour = None
        self.next_retry_at = 0.0
        self.last_gate_reason = None

    def _current_gate_reason(self, database: OutboxStore) -> str | None:
        if not is_telegram_delivery_authorized():
            return "delivery_not_authorized"
        config = getattr(database, "config", None)
        db_name = getattr(config, "db_name", None)
        gate_status = get_outbox_enqueue_gate_status(database=db_name, config=config)
        return gate_status["enqueue_blocked_reason"]

    def _schedule_backoff(self, now: float, hour: int, reason: str) -> None:
        next_hour_boundary = float((hour + 1) * 3600)
        self.next_retry_at = min(now + self.backoff_seconds, next_hour_boundary)
        if reason != self.last_gate_reason:
            logger.warning(
                "Paper performance report enqueue blocked (%s); backing off until next retry or hour boundary",
                reason,
            )
            self.last_gate_reason = reason

    def step(self, database: OutboxStore, now: float) -> bool:
        hour = int(now) // 3600
        if hour == self.last_hour:
            return False
        if now < self.next_retry_at:
            return False

        gate_reason = self._current_gate_reason(database)
        if gate_reason is not None:
            self._schedule_backoff(now, hour, gate_reason)
            return False

        queued = queue_current_hour(database, now)
        if queued:
            self.last_hour = hour
            self.next_retry_at = 0.0
            if self.last_gate_reason is not None:
                logger.info("Paper performance report enqueue gate cleared (was %s)", self.last_gate_reason)
                self.last_gate_reason = None
            logger.info("Paper performance report queued for hour %s", hour)
            return True

        self._schedule_backoff(now, hour, "enqueue_rejected")
        return False


def main():
    logging.basicConfig(level=logging.INFO, format="%(asctime)s [%(levelname)s] %(message)s")
    scheduler = PaperReportScheduler()
    database = None
    while True:
        if pause_gate("paper_report", "paper_report", 30):
            continue
        try:
            heartbeat("paper_report")
        except Exception as exc:
            logger.warning("Paper performance report heartbeat failed (%s)", type(exc).__name__)
        now = time.time()
        try:
            if database is None or database.pool is None:
                database = OutboxStore(OutboxConfig(), logger)
            scheduler.step(database, now)
        except Exception as exc:
            logger.warning("Paper performance report scheduler failed (%s)", type(exc).__name__)
        time.sleep(30)


if __name__ == "__main__":
    main()
