"""Scoped comparison of frozen read receipts with current persisted market rows."""
import json
from db.db import get_pool,_owned_cursor
from ai.news_market_provenance import capture_read,reconcile_read

def _object(value):
    if isinstance(value,(str,bytes)):
        value=json.loads(value)
    return value if isinstance(value,dict) else {}

def _compare(cur, receipt, symbol, market, timeframe, kind):
    if not isinstance(receipt,dict) or receipt.get("status")!="recorded_read":
        return reconcile_read(receipt,[])
    if any(receipt.get(k)!=v for k,v in (("symbol",symbol),("market",market),
                                          ("timeframe",timeframe),("kind",kind))):
        return {"status":"receipt_scope_mismatch","execution_authorized":False}
    bars=receipt.get("bars")
    if not isinstance(bars,list) or not 1<=len(bars)<=50:
        return {"status":"receipt_integrity_failure","execution_authorized":False}
    rebuilt=capture_read(bars,symbol,market,timeframe,receipt.get("read_completed_ms"),kind=kind)
    if rebuilt!=receipt:
        return {"status":"receipt_integrity_failure","execution_authorized":False}
    cur.execute("""
        SELECT open_time,close_time,open,high,low,close,volume,is_closed FROM ohlcv
        WHERE symbol=%s AND market=%s AND timeframe=%s AND open_time BETWEEN %s AND %s
        ORDER BY open_time LIMIT 51
    """,(symbol,market,timeframe,bars[0]["open_time"],bars[-1]["open_time"]))
    return reconcile_read(receipt,cur.fetchall())

def reconcile_evaluation(evaluation_id):
    with _owned_cursor(get_pool().get_connection(),dictionary=True) as cur:
        cur.execute("""
            SELECT e.symbol,e.market,e.timeframe,e.evidence,r.result AS reaction
            FROM news_risk_evaluations e LEFT JOIN news_risk_reactions r ON r.evaluation_id=e.id
            WHERE e.id=%s
        """,(evaluation_id,))
        row=cur.fetchone()
        if not row:
            raise LookupError("Evaluation not found")
        scope=(row["symbol"],row["market"],row["timeframe"])
        ctx=_object(_object(row["evidence"]).get("market_context"))
        reaction=_object(row["reaction"])
        initial=_compare(cur,ctx.get("market_read_receipt"),*scope,"initial_context")
        observed=_compare(cur,reaction.get("market_read_receipt"),*scope,"reaction")
        funding={"status":"receipt_unavailable","source_ingestion_time_known":False}
        stamp=ctx.get("settled_funding_event_ms")
        mark=ctx.get("settled_funding_mark_price")
        rate=ctx.get("settled_funding_rate")
        if type(stamp) is int and mark is not None and rate is not None and type(ctx.get("funding_read_completed_ms")) is int:
            cur.execute("""SELECT mark_price,funding_rate FROM funding_rate
                WHERE symbol=%s AND event_time=%s AND next_funding_time IS NULL AND index_price IS NULL LIMIT 2""",(scope[0],stamp))
            rows=cur.fetchall()
            if len(rows)==1 and rows[0]["mark_price"] is not None and rows[0]["funding_rate"] is not None:
                fields=[k for k,expected in (("mark_price",mark),("funding_rate",rate))
                        if float(rows[0][k])!=expected]
                funding={"status":"different_or_missing" if fields else "matches_recorded_read",
                         "changed_fields":fields,"source_ingestion_time_known":False}
            else:
                funding={"status":"different_or_missing","source_ingestion_time_known":False}
    return {"evaluation_id":evaluation_id,"initial_context":initial,"reaction":observed,"funding":funding,
            "scope":"current_database_vs_recorded_inputs","point_in_time_ingestion_proven":False,
            "execution_authorized":False}
