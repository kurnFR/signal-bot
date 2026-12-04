"""Database-timed registration and first-result-only validation archive."""
import json
from datetime import timezone
from db.db import get_pool,_owned_cursor,get_strategy_auto_promotion_policy
from db.news_confirmation_research import get_research_report
from ai.backtest_news_confirmation import run_backtest
from ai.news_confirmation_validation import build_protocol, evaluate_protocol, canonical, engine_fingerprint, iso

class ValidationConflict(ValueError):
    pass

def _decode(value):
    return json.loads(value) if isinstance(value,(str,bytes)) else value

def _read(row):
    protocol=_decode(row["protocol"])
    if canonical(protocol)[1]!=row["protocol_hash"] or protocol["development_run_id"]!=row["development_run_id"]:
        raise ValueError("Validation protocol integrity failure")
    if any(protocol[k]!=iso(row[c]) for k,c in (("registered_at","registered_at"),("start_at","starts_at"),("end_at","ends_at"))):
        raise ValueError("Validation timestamps mismatch")
    result=_decode(row["result"]) if row["result"] is not None else None
    if result is not None:
        if (canonical(result)[1]!=row["result_hash"] or result.get("protocol_sha256")!=row["protocol_hash"]
                or result.get("execution_authorized") is not False or result.get("promotion_eligible") is not False
                or row["finalized_at"] is None or row["finalized_at"]<row["ends_at"]):
            raise ValueError("Validation result integrity failure")
    elif row["result_hash"] is not None or row["finalized_at"] is not None:
        raise ValueError("Inconsistent validation result state")
    return {"id":row["id"],"protocol_sha256":row["protocol_hash"],"protocol":protocol,
            "result_sha256":row["result_hash"],"result":result,
            "finalized_at":iso(row["finalized_at"]) if row["finalized_at"] else None,
            "promotion_eligible":False,"execution_authorized":False}

def get_plan(plan_id):
    with _owned_cursor(get_pool().get_connection(),dictionary=True) as cur:
        cur.execute("SELECT * FROM news_confirmation_validation_plans WHERE id=%s",(plan_id,))
        row=cur.fetchone()
    if not row:
        raise LookupError("Validation plan not found")
    return _read(row)

def register_plan(development_run_id,days,user_id):
    if any(type(v) is not int or v<=0 for v in (development_run_id,user_id)) or type(days) is not int or not 7<=days<=30:
        raise ValueError("Invalid registration parameters")
    dev=get_research_report(development_run_id)
    policy=get_strategy_auto_promotion_policy()
    fingerprint=engine_fingerprint()
    # No client timestamps/settings or submitted result accepted.
    conn=get_pool().get_connection()
    with _owned_cursor(conn,dictionary=True) as cur:
        cur.execute("SELECT run_key FROM news_confirmation_research_runs WHERE id=%s FOR UPDATE",(development_run_id,))
        row=cur.fetchone()
        if not row or row["run_key"]!=dev["report_sha256"]:
            raise ValidationConflict("Development report changed")
        cur.execute("SELECT * FROM news_confirmation_validation_plans WHERE development_run_id=%s",(development_run_id,))
        existing=cur.fetchone()
        if existing:
            plan=_read(existing)
            if plan["protocol"]["days"]!=days:
                raise ValidationConflict("Development run already has an immutable validation plan")
            conn.commit()
            return plan
        cur.execute("SELECT UTC_TIMESTAMP(6) AS now_utc")
        now=cur.fetchone()["now_utc"].replace(tzinfo=timezone.utc)
        protocol=build_protocol(dev,policy,now,days,fingerprint)
        raw,digest=canonical(protocol)
        from ai.news_risk import utc_timestamp
        cur.execute("""
            INSERT INTO news_confirmation_validation_plans
            (development_run_id,protocol_hash,protocol,registered_at,registered_by,starts_at,ends_at)
            VALUES (%s,%s,%s,%s,%s,%s,%s)
        """,(development_run_id,digest,raw,now.replace(tzinfo=None),user_id,
             utc_timestamp(protocol["start_at"]).replace(tzinfo=None),
             utc_timestamp(protocol["end_at"]).replace(tzinfo=None)))
        plan_id=cur.lastrowid
        cur.execute("SELECT * FROM news_confirmation_validation_plans WHERE id=%s",(plan_id,))
        plan=_read(cur.fetchone())
        conn.commit()
        return plan

def finalize_plan(plan_id,user_id):
    if any(type(v) is not int or v<=0 for v in (plan_id,user_id)):
        raise ValueError("Invalid finalization identity")
    plan=get_plan(plan_id)
    if plan["result"] is not None:
        return plan
    with _owned_cursor(get_pool().get_connection(),dictionary=True) as cur:
        cur.execute("SELECT UTC_TIMESTAMP(6) AS now_utc")
        now=cur.fetchone()["now_utc"].replace(tzinfo=timezone.utc)
    # Compute without holding a row lock or pooled connection.
    result=evaluate_protocol(plan["protocol"],now,engine_fingerprint(),run_backtest)
    raw,digest=canonical(result)
    conn=get_pool().get_connection()
    with _owned_cursor(conn,dictionary=True) as cur:
        cur.execute("""
            UPDATE news_confirmation_validation_plans SET result=%s,result_hash=%s,
                finalized_at=UTC_TIMESTAMP(6),finalized_by=%s
            WHERE id=%s AND protocol_hash=%s AND result IS NULL AND ends_at<=UTC_TIMESTAMP(6)
        """,(raw,digest,user_id,plan_id,plan["protocol_sha256"]))
        cur.execute("SELECT * FROM news_confirmation_validation_plans WHERE id=%s",(plan_id,))
        row=cur.fetchone()
        if not row or row["protocol_hash"]!=plan["protocol_sha256"] or row["result"] is None:
            raise ValidationConflict("Validation plan changed or finalization was rejected")
        saved=_read(row)
        conn.commit()
        return saved
