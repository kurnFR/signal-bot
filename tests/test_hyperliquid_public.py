from unittest.mock import Mock, MagicMock
import pytest
from wallet_tracker.hyperliquid_public import parse_fills,parse_positions,HyperliquidPublic
from wallet_tracker.capture_hyperliquid import capture

W="0x"+"ab"*20
T=1800000000000
def fill(**kw):
    return {"coin":"BTC","tid":123,"time":T,"hash":"0x"+"ab"*32,"side":"A","px":"85000.1",
            "sz":"0.2","startPosition":"0.1","closedPnl":"10.5","fee":"0.1","feeToken":"USDC","dir":"Long > Short",**kw}
def test_flip_and_dedup():
    result=parse_fills([fill(),fill()],T-100,T)
    assert result["returned"]==2
    assert result["history_complete"] is False
    assert len(result["fills"])==1
    row=result["fills"][0]
    assert row["action"]=="flip"
    assert row["end_position"]=="-0.1"
    assert row["closed_pnl_usdc"]=="10.5"
    assert row["fee_usdc"]=="0.1"
@pytest.mark.parametrize("change",[{"coin":"@107"},{"coin":"xyz:BTC"},{"coin":"PURR/USDC"},{"dir":"Sell"}])
def test_spot_and_builder_dex_excluded(change):
    result=parse_fills([fill(**change)],T-100,T)
    assert result["fills"]==[] and result["excluded"]==1
@pytest.mark.parametrize("change",[{"time":T+1},{"feeToken":"HYPE"},{"px":"NaN"},{"tid":True},{"sz":"0"}])
def test_invalid_fill_rejected(change):
    with pytest.raises(ValueError):
        parse_fills([fill(**change)],T-100,T)
def test_duplicate_conflict():
    with pytest.raises(ValueError,match="Conflicting"):
        parse_fills([fill(),fill(px="90000")],T-100,T)
def test_response_limit_is_not_history_coverage():
    result=parse_fills([fill(tid=i) for i in range(2000)],T-100,T)
    assert result["response_cap_reached"] is True
    assert result["history_complete"] is False
def test_positions():
    payload={"time":T,"assetPositions":[{"type":"oneWay","position":{"coin":"BTC","szi":"-0.1","entryPx":"85000",
        "positionValue":"8400","unrealizedPnl":"100","leverage":{"type":"cross","value":3}}}]}
    result=parse_positions(payload,T+100)
    assert result["positions"][0]["side"]=="SHORT"
    assert result["positions"][0]["unrealized_pnl_usdc"]=="100"
    assert result["account_equity"] is None
    assert result["execution_authorized"] is False
    with pytest.raises(ValueError):
        parse_positions(payload,T+120001)
def test_keyless_client_only_public_info():
    s=MagicMock()
    resp=s.post.return_value.__enter__.return_value
    resp.status_code=200
    resp.iter_content.return_value=[b"[]"]
    client=HyperliquidPublic(s)
    result=client.fills(W,T-100,T)
    assert result["fills"]==[]
    args,kwargs=s.post.call_args
    assert args==("https://api.hyperliquid.xyz/info",)
    assert kwargs["json"]=={"type":"userFillsByTime","user":W,"startTime":T-100,"endTime":T,"aggregateByTime":False}
    assert kwargs["allow_redirects"] is False
    resp.status_code=429
    with pytest.raises(ValueError,match="429"):
        client.fills(W,T-100,T)
    assert s.post.call_count==2
def test_capture_never_conflates_positions_and_fills():
    client=Mock()
    client.fills.return_value={"fills":[],"response_cap_reached":False,"excluded":0}
    client.positions.return_value={"positions":[]}
    store=Mock(return_value={"observed_fills":0})
    result=capture(W,client,store,T)
    store.assert_called_once()
    assert result["history_complete"] is False
    assert result["execution_authorized"] is False
