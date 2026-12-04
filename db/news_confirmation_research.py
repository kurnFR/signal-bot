"""Immutable server-generated research history, separate from promotable runs."""
import hashlib
import json
from ai.news_confirmation_backtest import STRATEGY_NAME
from db.db import get_pool, _owned_cursor

MAX_REPORT_BYTES=512*1024

def _encode(report):
    if (not isinstance(report,dict) or report.get("strategy_name")!=STRATEGY_NAME
            or report.get("scope")!="single_stream_confirmation_research"
            or report.get("execution_authorized") is not False
            or report.get("promotion_eligible") is not False):
        raise ValueError("Not a research-only report")
    raw=json.dumps(report,sort_keys=True,separators=(",",":"),allow_nan=False)
    encoded=raw.encode("utf-8")
    if len(encoded)>MAX_REPORT_BYTES:
        raise ValueError("Research report exceeds storage bound")
    return raw,hashlib.sha256(encoded).hexdigest()

def save_research_report(report,user_id):
    if type(user_id) is not int or user_id<=0:
        raise ValueError("Invalid operator identity")
    raw,digest=_encode(report)
    conn=get_pool().get_connection()
    with _owned_cursor(conn,dictionary=True) as cur:
        cur.execute("""
            INSERT INTO news_confirmation_research_runs
                (run_key,strategy_name,symbol,market,timeframe,cutoff_ms,saved_by,saved_at,report)
            VALUES (%s,%s,%s,%s,%s,%s,%s,UTC_TIMESTAMP(6),%s)
            ON DUPLICATE KEY UPDATE run_key=VALUES(run_key)
        """,(digest,STRATEGY_NAME,report["symbol"],report["market"],report["timeframe"],
             report["cutoff_ms"],user_id,raw))
        cur.execute("SELECT id FROM news_confirmation_research_runs WHERE run_key=%s",(digest,))
        run_id=cur.fetchone()["id"]
        conn.commit()
    return {"id":run_id,"report_sha256":digest,"promotion_eligible":False}

def list_research_reports(symbol=None, before_id=None, limit=20):
    if type(limit) is not int or not 1<=limit<=50:
        raise ValueError("Invalid page limit")
    where=["strategy_name=%s"]
    params=[STRATEGY_NAME]
    if symbol:
        where.append("symbol=%s")
        params.append(symbol.upper())
    if before_id is not None:
        where.append("id<%s")
        params.append(before_id)
    with _owned_cursor(get_pool().get_connection(),dictionary=True) as cur:
        cur.execute("""
            SELECT id,run_key,symbol,market,timeframe,cutoff_ms,saved_at,
                   JSON_EXTRACT(report,'$.closed_trades') AS closed_trades,
                   JSON_EXTRACT(report,'$.net_pnl_after_recorded_costs') AS net_pnl,
                   JSON_EXTRACT(report,'$.sample_complete') AS sample_complete
            FROM news_confirmation_research_runs WHERE """+" AND ".join(where)+
            " ORDER BY id DESC LIMIT %s",(*params,limit+1))
        rows=cur.fetchall()
    more=len(rows)>limit
    rows=rows[:limit]
    for row in rows:
        row["saved_at"]=row["saved_at"].isoformat()+"Z"
        for key in ("closed_trades","net_pnl","sample_complete"):
            value=row[key]
            row[key]=json.loads(value) if isinstance(value,(str,bytes)) else value
    return {"runs":rows,"next_before_id":rows[-1]["id"] if more else None,
            "strategy_name":STRATEGY_NAME,"promotion_eligible":False}

def get_research_report(run_id):
    with _owned_cursor(get_pool().get_connection(),dictionary=True) as cur:
        cur.execute("SELECT id,run_key,saved_at,report FROM news_confirmation_research_runs WHERE id=%s AND strategy_name=%s",
                    (run_id,STRATEGY_NAME))
        row=cur.fetchone()
    if not row:
        raise LookupError("Research run not found")
    report=row["report"]
    if isinstance(report,(str,bytes)):
        report=json.loads(report)
    _,digest=_encode(report)
    if digest!=row["run_key"]:
        raise ValueError("Research report integrity check failed")
    return {"id":row["id"],"report_sha256":digest,"saved_at":row["saved_at"].isoformat()+"Z",
            "report":report,"promotion_eligible":False}
