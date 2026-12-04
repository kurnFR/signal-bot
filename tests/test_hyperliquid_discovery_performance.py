from unittest.mock import AsyncMock, MagicMock
import asyncio
import pytest
from wallet_tracker.hyperliquid_discovery import parse_trades,summarize,sample,URL
from wallet_tracker.hyperliquid_performance import summarize_fills,MAX_ROWS
from wallet_tracker.hyperliquid_public import parse_fills

NOW=1800000000000
W="0x"+"ab"*20
W2="0x"+"cd"*20

def public_trade(**changes):
    return {"coin":"BTC","time":NOW,"tid":7,"hash":"0x"+"ef"*32,"px":"85000","sz":"0.2","users":[W,W2],**changes}

def trades(*items):
    return parse_trades({"channel":"trades","data":list(items)},"BTC",NOW)

def test_discovery_counts_both_participants_and_deduplicates():
    rows=trades(public_trade(),public_trade(),public_trade(tid=8,users=[W,W]))
    result=summarize(rows,"BTC")
    assert result["observed_unique_trades"]==2
    assert result["wallets"]==[
        {"wallet":W,"observed_trade_count":2,"observed_notional_usdc":"34000.0"},
        {"wallet":W2,"observed_trade_count":1,"observed_notional_usdc":"17000.0"}]
    assert result["profitability_established"] is False
    assert result["coverage_complete"] is False
    assert result["execution_authorized"] is False

def test_composite_trade_identity_and_conflict():
    rows=trades(public_trade(),public_trade(time=NOW-1))
    assert summarize(rows,"BTC")["observed_unique_trades"]==2
    with pytest.raises(ValueError,match="Conflicting"):
        summarize(trades(public_trade(),public_trade(px="90000")),"BTC")

@pytest.mark.parametrize("change",[{"time":NOW+1},{"coin":"ETH"},{"users":[W]},{"sz":"NaN"},{"tid":True}])
def test_invalid_public_trade(change):
    with pytest.raises(ValueError):
        trades(public_trade(**change))

def test_filters_small_activity_and_limits_results():
    assert summarize(trades(public_trade(sz="0.001")),"BTC")["wallets"]==[]
    result=summarize(trades(public_trade()),"BTC",limit=1)
    assert result["eligible_wallets"]==2
    assert result["sample_truncated"] is True

def test_subscription_rejects_mismatched_ack():
    ws=AsyncMock()
    ws.recv.return_value='{"channel":"subscriptionResponse","data":{}}'
    cm=MagicMock()
    cm.__aenter__.return_value=ws
    connect=MagicMock(return_value=cm)
    with pytest.raises(ValueError,match="acknowledgement"):
        asyncio.run(sample("BTC",5,connect=connect))
    assert connect.call_args.args==(URL,)
    ws.send.assert_awaited_once()

def fill(**changes):
    return {"coin":"BTC","tid":1,"time":NOW,"hash":"0x"+"ab"*32,"side":"A","px":"85000",
            "sz":"0.1","startPosition":"0.1","closedPnl":"10.5","fee":"0.1","feeToken":"USDC","dir":"Close Long",**changes}

def test_performance_separate_fees_no_fabricated_net_pnl():
    rows=parse_fills([fill(),fill(tid=2,coin="ETH",closedPnl="-1.25",fee="-0.01")],NOW-1000,NOW)["fills"]
    result=summarize_fills(W,rows,NOW-1000,NOW)
    assert result["reported_closed_pnl_usdc"]=="9.25"
    assert result["reported_fees_usdc"]=="0.09"
    assert result["observed_fills"]==2
    assert result["pairs"][0]["coin"]=="BTC"
    assert result["pairs"][0]["closing_or_reducing_fills"]==1
    for key in ("fee_adjusted_net_pnl_usdc","roi_pct","trade_win_rate_pct","trade_profit_factor","closed_trades","funding_pnl_usdc"):
        assert result[key] is None
    assert result["ranking_eligible"] is False
    assert result["history_complete"] is False
    assert result["execution_authorized"] is False
    assert summarize_fills(W,rows[:1],NOW-1000,NOW,"BTC")["observed_fills"]==1

def test_no_data_duplicate_future_and_overbound():
    assert summarize_fills(W,[],NOW-1000,NOW)["status"]=="no_observed_fills"
    row=parse_fills([fill()],NOW-1000,NOW)["fills"][0]
    with pytest.raises(ValueError):
        summarize_fills(W,[row,row],NOW-1000,NOW)
    with pytest.raises(ValueError):
        summarize_fills(W,[row],NOW-1000,NOW-1)
    assert summarize_fills(W,[None]*(MAX_ROWS+1),NOW-1000,NOW)["status"]=="sample_limit_exceeded"


def test_mariadb_performance_as_of_excludes_late_received_fills():
    from contextlib import closing
    import uuid
    from db.db import get_pool
    from db.hyperliquid_wallet_reads import store_wallet_read,wallet_performance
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
        for tid,received in [(1,NOW),(2,NOW+1)]:
            batch={**parse_fills([fill(tid=tid)],NOW-1000,NOW),
                   "start_ms":NOW-1000,"end_ms":NOW,"received_ms":received}
            store_wallet_read(wallet,batch,{"received_ms":received,"positions":[]},connection=conn)
        report=wallet_performance(wallet,NOW-1000,NOW)
        assert report["observed_fills"]==1
        assert report["reported_closed_pnl_usdc"]=="10.5"
        assert wallet_performance(wallet,NOW-1000,NOW+1)["observed_fills"]==2
        assert wallet_performance(wallet,NOW-1000,NOW,"ETH")["observed_fills"]==0
        with closing(conn.cursor()) as cur:
            cur.execute("UPDATE hyperliquid_wallet_fills SET payload=JSON_SET(payload,'$.price','1') WHERE wallet=%s AND tid=1",(wallet,))
            conn.commit()
        with pytest.raises(ValueError,match="integrity"):
            wallet_performance(wallet,NOW-1000,NOW)
    finally:
        if isolated:
            with closing(conn.cursor()) as cur:
                cur.execute("DELETE FROM hyperliquid_wallet_reads WHERE wallet=%s",(wallet,))
                cur.execute("DELETE FROM hyperliquid_wallet_fills WHERE wallet=%s",(wallet,))
                conn.commit()
        conn.close()
