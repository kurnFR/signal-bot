"""Store each provider response atomically; never backdate availability."""
from db.db import get_pool, _owned_cursor

def store_etf_flows(rows):
    if not rows:
        return
    conn = get_pool().get_connection()
    with _owned_cursor(conn) as cur:
        cur.executemany("""
            INSERT INTO news_etf_flow_observations (asset,trading_day,received_ms,net_flow_usd)
            VALUES (%s,%s,%s,%s)
            ON DUPLICATE KEY UPDATE id=id
        """, rows)
        conn.commit()

def latest_etf_flows(asset, cutoff_ms):
    with _owned_cursor(get_pool().get_connection(), dictionary=True) as cur:
        cur.execute("""
            SELECT trading_day,received_ms,net_flow_usd
            FROM news_etf_flow_observations
            WHERE asset=%s AND received_ms=(
                SELECT MAX(received_ms) FROM news_etf_flow_observations
                WHERE asset=%s AND received_ms<=%s
            )
            ORDER BY trading_day DESC LIMIT 11
        """, (asset,asset,cutoff_ms))
        return cur.fetchall()
