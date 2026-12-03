"""Opt-in hourly risk digest using the existing durable Telegram outbox."""
import logging
import time
from db.db import get_news_risk_digest_candidates, heartbeat
from db.service_control import pause_gate
from db.news_risk_delivery import risk_delivery_enabled, risk_delivery_ceiling_open
from notifications.news_risk_digest import format_risk_digest
from notifications.telegram_notifier import is_telegram_delivery_authorized
from paper.outbox_store import OutboxConfig, OutboxStore

logger = logging.getLogger(__name__)
FLAG = "NEWS_RISK_TELEGRAM_ENABLED"
FRESH_SECONDS = 900

def enabled():
    return risk_delivery_ceiling_open()

def queue_risk_digest(database, now):
    if not enabled() or not risk_delivery_enabled() or not is_telegram_delivery_authorized(require_explicit_setting=True):
        return False
    hour = int(now) // 3600
    start = max(hour * 3600, now - FRESH_SECONDS)
    rows = get_news_risk_digest_candidates(int(start * 1000), int(now * 1000))
    text = format_risk_digest(rows)
    if not text:
        return False
    return database.enqueue_telegram_outbox_event(
        event_key=f"news-risk-digest:{hour}",
        event_type="operational",
        payload={"text": text, "news_risk_expires_at": int(now) + 300},
        deduplicate=True,
    )

def run():
    database = None
    last_hour = None
    while True:
        if pause_gate("news_ai", "news_risk_digest", 60):
            continue
        try:
            now = time.time()
            if not enabled():
                heartbeat("news_risk_digest", detail="Risk delivery disabled")
            elif last_hour != int(now) // 3600:
                if database is None or database.pool is None:
                    database = OutboxStore(OutboxConfig(), logger)
                if queue_risk_digest(database, now):
                    last_hour = int(now) // 3600
                heartbeat("news_risk_digest", detail="Risk digest scheduler active")
            else:
                heartbeat("news_risk_digest", detail="Hourly digest already queued")
        except Exception:
            logger.exception("News risk digest scheduler failed")
            heartbeat("news_risk_digest", status="error", detail="Risk digest scheduler failed")
        time.sleep(60)
