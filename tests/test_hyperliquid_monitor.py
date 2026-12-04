from unittest.mock import Mock
import pytest
from wallet_tracker.hyperliquid_monitor import WeightedLimiter,next_window,poll_cycle,selected_wallets,OVERLAP_MS
from wallet_tracker.hyperliquid_public import WINDOW_MS,HyperliquidRateLimited,retry_delay

NOW=1800000000000
W="0x"+"ab"*20
W2="0x"+"cd"*20

def test_weight_budget_and_cooldown():
    elapsed=[0.0]
    def sleep(s):
        elapsed[0]+=s
    limiter=WeightedLimiter(clock=lambda:elapsed[0],sleep=sleep)
    for _ in range(5):
        limiter.reserve(120)
    assert elapsed[0]==0
    limiter.reserve(2)
    assert elapsed[0]==60
    limiter.defer(180)
    limiter.reserve(120)
    assert elapsed[0]==240

def test_incremental_overlap_cap_and_gap():
    assert next_window(NOW,None)["start_ms"]==NOW-WINDOW_MS
    previous={"fills_start_ms":NOW-1000000,"fills_end_ms":NOW-600000,"response_cap_reached":0}
    assert next_window(NOW,previous)["start_ms"]==NOW-600000-OVERLAP_MS
    capped={**previous,"response_cap_reached":1}
    assert next_window(NOW,capped)["start_ms"]==NOW-1000000-OVERLAP_MS
    old={"fills_start_ms":NOW-2*WINDOW_MS,"fills_end_ms":NOW-WINDOW_MS-1234,"response_cap_reached":0}
    assert next_window(NOW,old)["prior_gap_ms"]==1234
    assert next_window(NOW,old)["start_ms"]==NOW-WINDOW_MS

def test_selected_wallets_normalized_and_bounded():
    assert selected_wallets(["0x"+"AB"*20])==[W]
    with pytest.raises(ValueError):
        selected_wallets([W,W])
    with pytest.raises(ValueError):
        selected_wallets([W]*6)

def test_rate_limit_stops_other_wallet_requests_and_never_persists():
    client=Mock()
    client.fills.side_effect=HyperliquidRateLimited(180)
    limiter=Mock()
    store=Mock()
    rows=poll_cycle([W,W2],client,limiter,lambda _:None,store,lambda:NOW)
    assert rows[0]["status"]=="rate_limited"
    assert len(rows)==1
    limiter.defer.assert_called_once_with(180)
    store.assert_not_called()
    client.positions.assert_not_called()
    assert retry_delay("180")==180 and retry_delay("invalid")==60

def test_poll_passes_gap_metadata_and_keeps_coverage_unknown():
    client=Mock()
    client.fills.return_value={"fills":[],"response_cap_reached":False}
    client.positions.return_value={"positions":[]}
    store=Mock(return_value={"observed_fills":0})
    results=poll_cycle([W],client,Mock(),lambda _:None,store,lambda:NOW)
    client.fills.assert_called_once_with(W,NOW-WINDOW_MS,NOW)
    assert store.call_args.args[1]["prior_gap_ms"] is None
    assert results[0]["history_complete"] is False
    assert results[0]["execution_authorized"] is False


def test_mariadb_incremental_archive_preserves_first_seen_and_gap():
    import uuid
    from contextlib import closing
    from db.db import get_pool
    from db.hyperliquid_wallet_reads import store_wallet_read, latest_wallet_read
    from wallet_tracker.hyperliquid_public import parse_fills
    wallet="0x"+uuid.uuid4().hex+"12345678"
    try:
        conn=get_pool().get_connection()
    except Exception:
        pytest.skip("MariaDB unavailable")
    isolated=False
    try:
        with closing(conn.cursor()) as cur:
            cur.execute("SELECT DATABASE()")
            isolated=cur.fetchone()[0]=="signal_bot_test"
        if not isolated:
            pytest.skip("Requires isolated signal_bot_test")
        raw={"coin":"BTC","tid":1,"time":NOW,"hash":"0x"+"ab"*32,"side":"B","px":"85000",
             "sz":"0.1","startPosition":"0","closedPnl":"0","fee":"0.1","feeToken":"USDC","dir":"Open Long"}
        batch={**parse_fills([raw],NOW-1000,NOW),"received_ms":NOW+1000,
               "start_ms":NOW-1000,"end_ms":NOW,"prior_gap_ms":1234,"previous_capped":True}
        positions={"received_ms":NOW+1001,"positions":[]}
        store_wallet_read(wallet,batch,positions,connection=conn)
        store_wallet_read(wallet,{**batch,"received_ms":NOW+2000},positions,connection=conn)
        assert latest_wallet_read(wallet,conn)=={"fills_start_ms":NOW-1000,"fills_end_ms":NOW,"response_cap_reached":0}
        with closing(conn.cursor()) as cur:
            cur.execute("SELECT COUNT(*),MIN(received_ms) FROM hyperliquid_wallet_fills WHERE wallet=%s",(wallet,))
            assert cur.fetchone()==(1,NOW+1000)
            cur.execute("SELECT prior_gap_ms,previous_capped FROM hyperliquid_wallet_reads WHERE wallet=%s ORDER BY id",(wallet,))
            assert cur.fetchall()==[(1234,1),(1234,1)]
        changed={**batch,"fills":[{**batch["fills"][0],"price":"90000"}]}
        with pytest.raises(ValueError,match="Conflicting stored fill"):
            store_wallet_read(wallet,changed,positions,connection=conn)
        with closing(conn.cursor()) as cur:
            cur.execute("SELECT COUNT(*) FROM hyperliquid_wallet_reads WHERE wallet=%s",(wallet,))
            assert cur.fetchone()[0]==2
    finally:
        if isolated:
            with closing(conn.cursor()) as cur:
                cur.execute("DELETE FROM hyperliquid_wallet_reads WHERE wallet=%s",(wallet,))
                cur.execute("DELETE FROM hyperliquid_wallet_fills WHERE wallet=%s",(wallet,))
            conn.commit()
        conn.close()
