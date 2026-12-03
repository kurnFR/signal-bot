"""Persist public Bybit observations; no inferred liquidation totals."""
from db.db import get_pool, _owned_cursor

def store_liquidation_observations(rows):
    if not rows:
        return
    conn = get_pool().get_connection()
    with _owned_cursor(conn) as cur:
        cur.executemany("""
            INSERT INTO news_liquidation_observations
              (frame_key,item_index,symbol,position_side,executed_size,bankruptcy_price,
               event_ms,source_ms,received_ms)
            VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s)
            ON DUPLICATE KEY UPDATE frame_key=VALUES(frame_key)
        """, rows)
        conn.commit()

def recent_liquidation_observations(symbol, as_of_ms):
    """Bounded sample of observations available at the candle cutoff."""
    with _owned_cursor(get_pool().get_connection(), dictionary=True) as cur:
        cur.execute("""
            SELECT position_side,executed_size,bankruptcy_price,event_ms,received_ms
            FROM news_liquidation_observations
            WHERE symbol=%s AND event_ms > %s AND event_ms <= %s
              AND received_ms <= %s
            ORDER BY event_ms DESC,id DESC LIMIT 501
        """, (symbol,as_of_ms-3600000,as_of_ms,as_of_ms))
        return cur.fetchall()
