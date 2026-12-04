"""Read-only bounded Hyperliquid archive dashboard. No network requests."""
import json
from db.db import get_pool,_owned_cursor
from db.hyperliquid_wallet_reads import wallet_performance
from wallet_tracker.hyperliquid_public import wallet_address
from db.hyperliquid_monitor_selection import read_selection

def dashboard(wallet,days,coin,end_ms):
    wallet=wallet_address(wallet)
    if type(days) is not int or not 1<=days<=30:
        raise ValueError("Invalid dashboard period")
    start=end_ms-days*86400000
    performance=wallet_performance(wallet,start,end_ms,coin)
    lifecycle=performance.get("lifecycle")
    if lifecycle:
        lifecycle["episode_details_truncated"]=len(lifecycle["episodes"])>100
        lifecycle["episodes"]=lifecycle["episodes"][-100:]
    with _owned_cursor(get_pool().get_connection(),dictionary=True) as cur:
        cur.execute("""SELECT received_ms,fills_start_ms,fills_end_ms,response_cap_reached,
            prior_gap_ms,previous_capped,position_snapshot FROM hyperliquid_wallet_reads
            WHERE wallet=%s AND received_ms<=%s ORDER BY received_ms DESC,id DESC LIMIT 1""",(wallet,end_ms))
        row=cur.fetchone()
        cur.execute("""SELECT COUNT(*) AS reads,COALESCE(SUM(response_cap_reached=1),0) AS capped,
            COALESCE(SUM(prior_gap_ms>0),0) AS gaps FROM hyperliquid_wallet_reads
            WHERE wallet=%s AND received_ms BETWEEN %s AND %s""",(wallet,start,end_ms))
        coverage=cur.fetchone()
    if row:
        raw=row.pop("position_snapshot")
        row["snapshot"]=json.loads(raw) if isinstance(raw,(str,bytes)) else raw
        row["age_ms"]=end_ms-row["received_ms"]
        row["freshness"]="stale" if row["age_ms"]>600000 else "recent_observation"
    return {"wallet":wallet,"days":days,"coin":coin,"as_of_ms":end_ms,"performance":performance,
            "latest_read":row,"observed_request_counts":{k:int(v) for k,v in coverage.items()},
            "history_complete":False,"ranking_eligible":False,"execution_authorized":False}

def overview():
    selection=read_selection()
    with _owned_cursor(get_pool().get_connection(),dictionary=True) as cur:
        cur.execute("SELECT DATABASE() AS db_name")
        isolated=cur.fetchone()["db_name"]=="signal_bot_test"
    return {**selection,"selection_writable":isolated,"scope":"main_perp_dex_only",
            "monitor_running":None,"history_complete":False}
