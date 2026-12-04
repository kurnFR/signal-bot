from unittest.mock import MagicMock
import pytest
from wallet_tracker.hyperliquid_ledger import parse_ledger,summarize_ledger
from wallet_tracker.hyperliquid_public import HyperliquidPublic,parse_fills
from wallet_tracker.hyperliquid_lifecycle import reconstruct_episodes
from db.hyperliquid_wallet_ledger import store_ledger_read

T=1800000000000
W="0x"+"ab"*20
H="0x"+"ab"*32

def funding(**changes):
    return {"time":T,"hash":H,"delta":{"type":"funding","coin":"BTC","usdc":" -2.5",
             "szi":"1","fundingRate":"0.0001",**changes}}

def ledger():
    return {"time":T,"hash":H,"delta":{"type":"deposit","usdc":"10000"}}

def batches(f=None,l=None):
    return (parse_ledger([funding()] if f is None else f,"userFunding",T-1000,T),
            parse_ledger([ledger()] if l is None else l,"userNonFundingLedgerUpdates",T-1000,T))

def test_funding_separate_from_deposit():
    f,l=batches()
    result=summarize_ledger(f,l)
    assert result["reported_funding_usdc_by_coin"]=={"BTC":"-2.5"}
    assert result["nonfunding_event_types"]=={"deposit":1}
    assert result["roi_pct"] is None and result["net_cash_flow_usdc"] is None
    assert result["ranking_eligible"] is False
    assert result["history_complete"] is False

def test_duplicate_funding_ambiguity_and_unsupported_dex():
    f,l=batches([funding(),funding(),funding(coin="xyz:BTC")])
    assert f["excluded"]==1
    assert summarize_ledger(f,l)["status"]=="ambiguous_funding_identity"
    assert summarize_ledger(f,l)["reported_funding_usdc_by_coin"] is None
    f,l=batches([])
    assert summarize_ledger(f,l)["reported_funding_usdc_by_coin"] is None

def test_bad_funding_and_future_event():
    with pytest.raises(ValueError):
        batches([funding(usdc="NaN")])
    with pytest.raises(ValueError):
        batches([{**funding(),"time":T+1}])
    with pytest.raises(ValueError):
        batches(l=[funding()])

def test_client_ledger_weight_and_request():
    session=MagicMock()
    response=session.post.return_value.__enter__.return_value
    response.status_code=200
    response.iter_content.return_value=[b"[]"]
    limiter=MagicMock()
    client=HyperliquidPublic(session,limiter)
    result=client.ledger(W,T-1000,T,"userFunding")
    assert result["events"]==[]
    limiter.reserve.assert_called_once_with(120)
    assert session.post.call_args.kwargs["json"]=={"type":"userFunding","user":W,"startTime":T-1000,"endTime":T}

def fill(tid,before,side,size,px,pnl="0",fee="1"):
    return {"coin":"BTC","tid":tid,"time":T+tid,"hash":H,"side":side,"px":px,
            "sz":size,"startPosition":before,"closedPnl":pnl,"fee":fee,"feeToken":"USDC","dir":"Perp"}

def episode(raw):
    return reconstruct_episodes(parse_fills(raw,T,T+100)["fills"])

def test_weighted_entry_partial_exit_and_pnl_comparison():
    result=episode([fill(1,"0","B","1","100"),fill(2,"1","B","1","120"),
                    fill(3,"2","A","1","130","20"),fill(4,"1","A","1","100","-10")])
    assert result["observed_flat_to_flat_episodes"]==1
    e=result["episodes"][0]
    assert e["reconstructed_gross_usdc"]=="10.00000000"
    assert e["modeled_after_fee_usdc"]=="6.00000000"
    assert e["reported_matches_gross"] is True
    assert e["reported_matches_after_fee"] is False
    assert result["fee_semantics_verified"] is False
    assert result["ranking_eligible"] is False

def test_short_rebate_and_incomplete_episode():
    result=episode([fill(1,"0","A","1","120",fee="-0.1"),fill(2,"-1","B","1","100","20",fee="1"),
                    fill(3,"0","B","1","100")])
    assert result["observed_flat_to_flat_episodes"]==1
    assert result["episodes"][0]["modeled_after_fee_usdc"]=="19.10000000"

def test_flip_left_boundary_and_discontinuity_never_count_as_complete():
    assert episode([fill(1,"1","A","1","100")])["episodes"]==[]
    assert episode([fill(1,"0","B","1","100"),fill(2,"1","A","2","120"),fill(3,"-1","B","1","100")])["episodes"]==[]
    result=episode([fill(1,"0","B","1","100"),fill(2,"2","A","2","120")])
    assert result["skipped_coins"]=={"BTC":"position_chain_discontinuity"}
    raw=[fill(1,"0","B","1","100"),{**fill(2,"1","A","1","110"),"time":T+1}]
    assert episode(raw)["skipped_coins"]=={"BTC":"ambiguous_same_millisecond_order"}

def test_receipt_requires_post_window_timestamp():
    f,l=batches()
    conn=MagicMock()
    with pytest.raises(ValueError,match="clock"):
        store_ledger_read(conn,W,{**f,"received_ms":T-1},{**l,"received_ms":T})
    conn.cursor.assert_not_called()
    result=store_ledger_read(conn,W,{**f,"received_ms":T},{**l,"received_ms":T+1})
    assert len(result["receipt_sha256"])==64
    conn.commit.assert_called_once()
