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


def reaction_performance(days=30, symbol=None, timeframe=None, now=None):
    """Bounded calendar window; only watch evaluations, never synthetic P&L."""
    from datetime import timedelta
    from ai.news_reaction_performance import summarize_reaction_groups
    if type(days) is not int or not 1 <= days <= 90:
        raise ValueError("days must be between 1 and 90")
    now = now or datetime.now(timezone.utc)
    end = now.astimezone(timezone.utc).replace(tzinfo=None)
    start = end - timedelta(days=days)
    clauses = ["e.status = 'watch_only'", "e.evaluated_at >= %s", "e.evaluated_at <= %s"]
    params = [start, end]
    if symbol:
        clauses.append("e.symbol = %s")
        params.append(symbol.upper())
    if timeframe:
        clauses.append("e.timeframe = %s")
        params.append(timeframe)
    sql = """
        SELECT symbol, market, timeframe, COUNT(*) AS evaluations,
            SUM(bias IN ('long','short')) AS directional,
            SUM(bias = 'neutral') AS neutral,
            SUM(bias NOT IN ('long','short','neutral')) AS unknown_bias,
            SUM(reaction_status IS NOT NULL) AS observed,
            SUM(CASE WHEN bias IN ('long','short') AND reaction_status = 'aligned' THEN 1 ELSE 0 END) AS aligned,
            SUM(CASE WHEN bias IN ('long','short') AND reaction_status = 'opposed' THEN 1 ELSE 0 END) AS opposed,
            SUM(CASE WHEN bias IN ('long','short') AND reaction_status = 'no_material_move' THEN 1 ELSE 0 END) AS flat_directional,
            SUM(CASE WHEN reaction_status = 'insufficient_data' THEN 1 ELSE 0 END) AS insufficient_data,
            SUM(CASE WHEN bias IN ('long','short') AND reaction_status IN ('aligned','opposed','no_material_move') THEN 1 ELSE 0 END) AS directional_observed
        FROM (
            SELECT e.symbol, e.market, e.timeframe,
                   COALESCE(JSON_UNQUOTE(JSON_EXTRACT(e.model_output, '$.bias')), '') AS bias,
                   r.status AS reaction_status
            FROM news_risk_evaluations e
            LEFT JOIN news_risk_reactions r ON r.evaluation_id = e.id AND r.observed_at <= %s
            WHERE """ + " AND ".join(clauses) + """
        ) AS observations
        GROUP BY symbol, market, timeframe
        ORDER BY symbol, market, timeframe
    """
    with _owned_cursor(get_pool().get_connection(), dictionary=True) as cur:
        cur.execute(sql, (end, *params))
        summary = summarize_reaction_groups(cur.fetchall())
    return {**summary, "days": days, "start_at": start.replace(tzinfo=timezone.utc).isoformat(),
            "end_at": end.replace(tzinfo=timezone.utc).isoformat(),
            "scope": "watch_evaluations_only", "execution_authorized": False}
