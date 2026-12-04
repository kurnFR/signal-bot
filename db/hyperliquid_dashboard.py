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


def leaderboard(coin,days,end_ms,min_fills):
    from decimal import Decimal
    from db.hyperliquid_discovery import latest_sample
    from wallet_tracker.hyperliquid_discovery import COINS
    if coin not in COINS or type(days) is not int or not 1<=days<=30 or type(min_fills) is not int or not 1<=min_fills<=10000:
        raise ValueError("Invalid leaderboard scope")
    selection=read_selection()
    wallets=selection["wallets"]
    sample=latest_sample(coin,end_ms)
    rows=[]
    excluded=[]
    for wallet in wallets:
        perf=wallet_performance(wallet,end_ms-days*86400000,end_ms,coin)
        pnl=perf.get("reported_closed_pnl_usdc")
        n=perf.get("observed_fills")
        if perf["status"]!="observed_partial_history" or type(n) is not int or n<min_fills or pnl is None:
            excluded.append({"wallet":wallet,"reason":"below_minimum_fills" if type(n) is int and n<min_fills else perf["status"]})
            continue
        rows.append({"wallet":wallet,"observed_fills":n,"reported_closed_pnl_usdc":pnl,
                     "reported_fees_usdc":perf["reported_fees_usdc"],"history_complete":False,
                     "ranking_eligible":False})
    rows.sort(key=lambda x:(Decimal(x["reported_closed_pnl_usdc"]).copy_negate(),x["wallet"]))
    return {"coin":coin,"days":days,"min_fills":min_fills,"as_of_ms":end_ms,
            "activity_sample":sample,"observed_pnl_rows":rows,"excluded_wallets":excluded,
            "selection_revision":selection["revision"],"selected_wallets":wallets,
            "ranking_basis":"reported_closed_pnl_selected_wallets_only",
            "history_complete":False,"ranking_eligible":False,"execution_authorized":False}
