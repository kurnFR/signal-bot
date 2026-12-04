from unittest.mock import patch,MagicMock
import pytest
from db.hyperliquid_discovery import build_receipt,store_sample
from db.hyperliquid_dashboard import leaderboard
from wallet_tracker.hyperliquid_discovery import parse_trades

T=1800000000000
W="0x"+"ab"*20
W2="0x"+"cd"*20
W3="0x"+"ef"*20

def observation():
    raw={"coin":"BTC","time":T,"tid":1,"hash":"0x"+"ab"*32,"px":"100000","sz":"1","users":[W,W2]}
    trades=parse_trades({"channel":"trades","data":[raw,raw]},"BTC",T)
    return {"started_ms":T-1000,"ended_ms":T,"trade_cap_reached":False,"trades":trades}

def test_reproducible_discovery_receipt():
    receipt=build_receipt("BTC",observation(),limit=1)
    report=receipt["report"]
    assert report["candidate_limit"]==1
    assert report["observed_unique_trades"]==1
    assert report["sample_truncated"] is True
    assert report["profitability_established"] is False
    assert build_receipt("BTC",receipt,report["minimum_trade_notional_usdc"],report["candidate_limit"])==receipt
    with pytest.raises(ValueError):
        build_receipt("BTC",{**observation(),"trade_cap_reached":True})

def test_archive_refuses_production_database():
    conn=MagicMock()
    cur=conn.cursor.return_value
    cur.fetchone.return_value=("crypto_signals",)
    with pytest.raises(PermissionError):
        store_sample(conn,"BTC",observation())
    conn.commit.assert_not_called()
    conn.rollback.assert_called_once()
    assert cur.execute.call_count==1

def test_leaderboard_same_scope_exact_decimal_and_no_profitability_claim():
    selected={"wallets":[W,W2,W3],"revision":3}
    def perf(wallet,start,end,coin):
        assert (start,end,coin)==(T-7*86400000,T,"BTC")
        if wallet==W3:
            return {"status":"no_observed_fills","observed_fills":0}
        return {"status":"observed_partial_history","observed_fills":10,
                "reported_closed_pnl_usdc":"9.999999999999999999" if wallet==W else "10",
                "reported_fees_usdc":"1"}
    with patch("db.hyperliquid_dashboard.read_selection",return_value=selected),patch("db.hyperliquid_discovery.latest_sample",return_value=None),patch("db.hyperliquid_dashboard.wallet_performance",side_effect=perf):
        result=leaderboard("BTC",7,T,10)
    assert [row["wallet"] for row in result["observed_pnl_rows"]]==[W2,W]
    assert result["excluded_wallets"]==[{"wallet":W3,"reason":"below_minimum_fills"}]
    assert result["ranking_eligible"] is False and result["execution_authorized"] is False
    assert result["activity_sample"] is None

def test_mariadb_discovery_receipt_roundtrip_and_deduplication():
    from contextlib import closing
    from db.db import get_pool
    from db.hyperliquid_discovery import latest_sample
    import time
    try:
        conn=get_pool().get_connection()
    except Exception:
        pytest.skip("MariaDB unavailable")
    isolated=False
    digest=None
    try:
        with closing(conn.cursor()) as cur:
            cur.execute("SELECT DATABASE()")
            isolated=cur.fetchone()[0]=="signal_bot_test"
        if not isolated:
            pytest.skip("Requires isolated signal_bot_test")
        now=int(time.time()*1000)
        raw={"coin":"SOL","time":now,"tid":1,"hash":"0x"+"ab"*32,"px":"100","sz":"200","users":[W,W2]}
        obs={"started_ms":now-1000,"ended_ms":now,"trade_cap_reached":False,
             "trades":parse_trades({"channel":"trades","data":[raw]},"SOL",now)}
        first=store_sample(conn,"SOL",obs)
        digest=first["receipt_sha256"]
        assert store_sample(conn,"SOL",obs)==first
        assert latest_sample("SOL",now)["receipt_sha256"]==digest
        with closing(conn.cursor()) as cur:
            cur.execute("SELECT COUNT(*) FROM hyperliquid_discovery_samples WHERE receipt_hash=%s",(digest,))
            assert cur.fetchone()[0]==1
    finally:
        if isolated and digest:
            with closing(conn.cursor()) as cur:
                cur.execute("DELETE FROM hyperliquid_discovery_samples WHERE receipt_hash=%s",(digest,))
            conn.commit()
        conn.close()
