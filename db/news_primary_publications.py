"""Bounded, append-only primary publication persistence."""
from datetime import timedelta
from db.db import get_pool, _owned_cursor

def store_publications(rows):
    if not rows:
        return
    conn = get_pool().get_connection()
    with _owned_cursor(conn) as cur:
        cur.executemany("""
            INSERT INTO news_primary_publications
              (publication_key,source,scope,url,headline,excerpt,published_at,retrieved_at)
            VALUES (%s,%s,%s,%s,%s,%s,%s,%s)
            ON DUPLICATE KEY UPDATE publication_key=VALUES(publication_key)
        """, [tuple(row[k] for k in ("publication_key","source","scope","url","headline",
                                    "excerpt","published_at","retrieved_at")) for row in rows])
        conn.commit()

def recent_primary_publications(cutoff):
    """Only versions observed by cutoff; missing collection is not negative evidence."""
    with _owned_cursor(get_pool().get_connection(), dictionary=True) as cur:
        cur.execute("""
            SELECT id,source,scope,url,headline,excerpt,published_at,retrieved_at
            FROM news_primary_publications
            WHERE published_at >= %s AND published_at <= %s AND retrieved_at <= %s
            ORDER BY published_at DESC,id DESC LIMIT 500
        """, (cutoff-timedelta(days=7), cutoff, cutoff))
        return cur.fetchall()
