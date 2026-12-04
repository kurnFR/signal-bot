"""Bounded, first-observed whale alert evidence."""
from db.db import get_pool,_owned_cursor

def store_whale_observation(row):
    conn=get_pool().get_connection()
    with _owned_cursor(conn) as cur:
        cur.execute("""
            INSERT INTO news_whale_observations
                (blockchain,tx_hash,asset,event_ms,received_ms,direction,from_kind,to_kind,
                 reported_quantity,reported_value_usd)
            VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)
            ON DUPLICATE KEY UPDATE id=id
        """,row)
        conn.commit()

def recent_whale_observations(asset,cutoff_ms):
    with _owned_cursor(get_pool().get_connection(),dictionary=True) as cur:
        cur.execute("""
            SELECT event_ms,received_ms,direction,reported_value_usd
            FROM news_whale_observations
            WHERE asset=%s AND event_ms>%s AND event_ms<=%s AND received_ms<=%s
            ORDER BY event_ms DESC,id DESC LIMIT 501
        """,(asset,cutoff_ms-3600000,cutoff_ms,cutoff_ms))
        return cur.fetchall()
