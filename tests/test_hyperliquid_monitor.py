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
