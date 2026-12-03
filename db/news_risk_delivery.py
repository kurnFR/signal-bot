"""Fail-closed operator opt-in for risk notifications, not trading."""
import os
import logging

logger = logging.getLogger(__name__)

def risk_delivery_ceiling_open():
    return os.getenv("NEWS_RISK_TELEGRAM_ENABLED", "").strip() == "1"

def risk_delivery_enabled(conn=None):
    """Check current persisted opt-in without cache; borrowed connection stays open."""
    if not risk_delivery_ceiling_open():
        return False
    own = conn is None
    try:
        if own:
            from db.db import get_pool
            conn = get_pool().get_connection()
        with conn.cursor() as cur:
            cur.execute("SELECT risk_telegram_enabled FROM news_ai_settings WHERE id=1")
            row = cur.fetchone()
        return bool(row and type(row[0]) is int and row[0] == 1)
    except Exception as exc:
        logger.warning("Risk delivery opt-in unavailable (%s)", type(exc).__name__)
        return False
    finally:
        if own and conn is not None:
            conn.close()
