"""Observation-only persistence for News AI reaction lifecycle."""
import json
from datetime import datetime, timezone
from db.db import get_pool, _owned_cursor

def due_evaluations(timeframe, cutoff_ms, limit=20):
    cutoff = datetime.fromtimestamp(cutoff_ms / 1000, timezone.utc).replace(tzinfo=None)
    with _owned_cursor(get_pool().get_connection(), dictionary=True) as cur:
        cur.execute("""
            SELECT e.id, e.symbol, e.market, e.timeframe, e.evaluated_at,
                   e.evidence, e.model_output
            FROM news_risk_evaluations e
            LEFT JOIN news_risk_reactions r ON r.evaluation_id = e.id
            WHERE e.status = 'watch_only' AND e.timeframe = %s
              AND e.evaluated_at <= %s AND r.evaluation_id IS NULL
            ORDER BY e.evaluated_at ASC, e.id ASC LIMIT %s
        """, (timeframe, cutoff, min(100, max(1, int(limit)))))
        return cur.fetchall()

def reaction_candles(symbol, market, timeframe, start_ms, end_ms, as_of_ms):
    with _owned_cursor(get_pool().get_connection(), dictionary=True) as cur:
        cur.execute("""
            SELECT open_time, close_time, open, close, is_closed
            FROM ohlcv
            WHERE symbol = %s AND market = %s AND timeframe = %s
              AND open_time >= %s AND open_time < %s
              AND close_time <= %s AND is_closed = 1
            ORDER BY open_time ASC LIMIT 4
        """, (symbol, market, timeframe, start_ms, end_ms, as_of_ms))
        return cur.fetchall()

def store_reaction(evaluation_id, observed_ms, result):
    if result["status"] == "pending":
        raise ValueError("Pending observations must not be finalized")
    observed = datetime.fromtimestamp(observed_ms / 1000, timezone.utc).replace(tzinfo=None)
    conn = get_pool().get_connection()
    with _owned_cursor(conn) as cur:
        cur.execute("""
            INSERT INTO news_risk_reactions (evaluation_id, observed_at, status, result)
            VALUES (%s,%s,%s,%s)
            ON DUPLICATE KEY UPDATE evaluation_id = VALUES(evaluation_id)
        """, (evaluation_id, observed, result["status"], json.dumps(result, allow_nan=False)))
        conn.commit()
