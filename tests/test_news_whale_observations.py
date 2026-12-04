from decimal import Decimal
from unittest.mock import Mock
import pytest
from collectors.news_whale_protocol import parse_alert
from ai.news_whale_evidence import summarize_whale_observations

NOW=1800000000000
def leg(kind=None,name=None):
    return {"owner_type":kind,"owner":name}
def alert(inputs=None,outputs=None):
    return {"type":"alert","channel_id":"fixture","blockchain":"bitcoin",
            "transaction_type":"transfer","timestamp":NOW//1000-60,
            "amounts":[{"symbol":"BTC","amount":"20.123456789","value_usd":2000000}],
            "transaction":{"hash":"a"*64,"timestamp":NOW//1000-60,"sub_transactions":[
                {"symbol":"BTC","transaction_type":"transfer",
                 "inputs":inputs if inputs is not None else [leg()],
                 "outputs":outputs if outputs is not None else [leg("exchange","example exchange")]}]}}
@pytest.mark.parametrize("inputs,outputs,expected",[
    ([leg()],[leg("exchange","a")],"to_labelled_exchange"),
    ([leg("exchange","a")],[leg()],"from_labelled_exchange"),
    ([leg("exchange","a")],[leg("exchange","a")],"same_exchange"),
    ([leg("exchange","a")],[leg("exchange","b")],"exchange_to_exchange"),
    ([leg()],[leg("exchange","a"),leg()],"ambiguous"),
    ([leg()],[leg()],"unclassified"),
    ([leg()],[leg("exchange",None)],"unclassified"),
])
def test_conservative_owner_classification(inputs,outputs,expected):
    result=parse_alert(alert(inputs,outputs),"fixture",NOW)
    assert result[5]==expected

def test_identity_and_native_scope():
    m=alert()
    assert parse_alert(m,"fixture",NOW)[0:3]==("bitcoin","a"*64,"BTC")
    with pytest.raises(ValueError):
        parse_alert(m,"wrong-channel",NOW)
    assert parse_alert(m,"fixture",NOW-61000) is None
    assert parse_alert(m,"fixture",NOW+3600000) is None
    m["amounts"][0]["symbol"]="WBTC"
    assert parse_alert(m,"fixture",NOW) is None
    m=alert()
    m["amounts"].append({"symbol":"ETH","amount":1,"value_usd":2000000})
    assert parse_alert(m,"fixture",NOW) is None

@pytest.mark.parametrize("value",[True,"NaN","Infinity","-1","0",None])
def test_invalid_amount(value):
    m=alert()
    m["amounts"][0]["value_usd"]=value
    with pytest.raises(ValueError):
        parse_alert(m,"fixture",NOW)

def test_threshold_and_transaction_timestamp():
    m=alert()
    m["amounts"][0]["value_usd"]=999999
    assert parse_alert(m,"fixture",NOW) is None
    m=alert()
    m["transaction"]["timestamp"]+=1
    with pytest.raises(ValueError):
        parse_alert(m,"fixture",NOW)

def test_summary_unknown_not_zero_no_net_flow():
    row=parse_alert(alert(),"fixture",NOW)
    obs={"event_ms":row[3],"received_ms":row[4],"direction":row[5],"reported_value_usd":row[9]}
    result=summarize_whale_observations("BTC",[obs],NOW)
    assert result["groups"]["to_labelled_exchange"]=={"count":1,"reported_value_usd":2000000}
    assert result["exchange_net_flow_usd"] is None
    assert result["coverage"]=="unknown"
    assert result["execution_authorized"] is False
    assert summarize_whale_observations("BTC",[],NOW)["observed_records"] is None
    assert summarize_whale_observations("BTC",[obs],NOW-1)["status"]=="invalid_observations"
    assert summarize_whale_observations("BTC",[obs]*501,NOW)["status"]=="sample_limit_exceeded"

def test_isolated_db_first_seen_idempotence():
    from db.db import get_pool
    from db.news_whale_observations import store_whale_observation,recent_whale_observations
    import uuid
    try:
        conn=get_pool().get_connection()
    except Exception:
        pytest.skip("MariaDB unavailable")
    isolated=False
    hash_value=uuid.uuid4().hex*2
    base=4000000000000
    try:
        with conn.cursor() as cur:
            cur.execute("SELECT DATABASE()")
            isolated=cur.fetchone()[0]=="signal_bot_test"
            if not isolated:
                pytest.skip("Requires isolated signal_bot_test")
        m=alert()
        m["transaction"]["hash"]=hash_value
        m["timestamp"]=base//1000-60
        m["transaction"]["timestamp"]=m["timestamp"]
        row=parse_alert(m,"fixture",base)
        store_whale_observation(row)
        store_whale_observation(parse_alert(m,"fixture",base+100))
        assert recent_whale_observations("BTC",base-1)==[]
        rows=recent_whale_observations("BTC",base+100)
        assert len(rows)==1
        assert rows[0]["received_ms"]==base
        assert rows[0]["reported_value_usd"]==Decimal("2000000")
    finally:
        if isolated:
            with conn.cursor() as cur:
                cur.execute("DELETE FROM news_whale_observations WHERE tx_hash=%s",(hash_value,))
                conn.commit()
        conn.close()


def test_redirect_refusal_and_quantity_precision():
    from collectors.news_whale_alert import NoRedirectConnect
    with pytest.raises(ValueError, match="redirect refused"):
        NoRedirectConnect.handle_redirect(None, "wss://other.example/path")
    m=alert()
    m["amounts"][0]["amount"]="20.123456789012345678"
    assert parse_alert(m,"fixture",NOW)[8]==Decimal("20.123456789012345678")
    m["amounts"][0]["amount"]="1e-30"
    with pytest.raises(ValueError):
        parse_alert(m,"fixture",NOW)
