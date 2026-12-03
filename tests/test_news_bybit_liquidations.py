from decimal import Decimal
from unittest.mock import Mock
import pytest
from collectors.bybit_liquidation_protocol import parse_frame
from ai.news_liquidation_evidence import summarize_liquidations

NOW = 1800000000000
def frame():
    return {"topic":"allLiquidation.BTCUSDT","type":"snapshot","ts":NOW-500,
            "data":[{"T":NOW-700,"s":"BTCUSDT","S":"Buy","v":"0.25","p":"80000.10"},
                    {"T":NOW-600,"s":"BTCUSDT","S":"Sell","v":"0.1","p":"81000"}]}

def test_position_side_and_precision():
    rows = parse_frame(frame(),NOW)
    assert rows[0][2:6] == ("BTCUSDT","long",Decimal("0.25"),Decimal("80000.10"))
    assert rows[1][3] == "short"
    assert rows[0][0] == rows[1][0]
    assert rows[0][1] != rows[1][1]
    assert parse_frame(frame(),NOW+1)[0][0] == rows[0][0]

def test_identical_items_in_one_frame_not_collapsed():
    f=frame()
    f["data"]=[f["data"][0],f["data"][0]]
    rows=parse_frame(f,NOW)
    assert rows[0][0]==rows[1][0]
    assert [r[1] for r in rows]==[0,1]

@pytest.mark.parametrize("field,value", [("S","LONG"),("s","ETHUSDT"),("v","NaN"),
    ("v","0"),("v","0.12345678901"),("p","-1"),("p","100000000000000"),
    ("T",NOW+1),("T",NOW-120001),("T",True)])
def test_invalid_item_rejected(field,value):
    f=frame()
    f["data"][0][field]=value
    with pytest.raises(ValueError):
        parse_frame(f,NOW)

@pytest.mark.parametrize("stamp",[NOW+1,NOW-120001,True])
def test_invalid_source_timestamp(stamp):
    f=frame()
    f["ts"]=stamp
    with pytest.raises(ValueError):
        parse_frame(f,NOW)

def dict_rows():
    return [dict(zip(("frame_key","item_index","symbol","position_side","executed_size",
                      "bankruptcy_price","event_ms","source_ms","received_ms"),row))
            for row in parse_frame(frame(),NOW)]

def test_partial_observations_not_global_or_execution_notional():
    result=summarize_liquidations(dict_rows(),NOW)
    assert result["status"]=="partial_observations"
    assert result["coverage"]=="unknown"
    assert result["observed_records"]==2
    assert result["long_size_at_bankruptcy_price_usdt"]==pytest.approx(20000.025)
    assert result["short_size_at_bankruptcy_price_usdt"]==8100
    assert result["global_liquidation_total"] is None
    assert result["execution_authorized"] is False

def test_absence_is_unknown_and_cutoff_prevents_lookahead():
    assert summarize_liquidations([],NOW)["observed_records"] is None
    assert summarize_liquidations(dict_rows(),NOW-1)["status"]=="invalid_observations"
    assert summarize_liquidations(dict_rows()*251,NOW)["status"]=="sample_limit_exceeded"
    result=summarize_liquidations(dict_rows()[:1],NOW)
    assert result["short_size_at_bankruptcy_price_usdt"] is None

def test_storage_idempotence_and_asof_query_on_isolated_db():
    from db.db import get_pool
    from db.news_liquidations import store_liquidation_observations,recent_liquidation_observations
    try:
        conn=get_pool().get_connection()
    except Exception:
        pytest.skip("MariaDB unavailable")
    import uuid
    symbol="ZZLIQ"+uuid.uuid4().hex[:10].upper()
    isolated=False
    try:
        with conn.cursor() as cur:
            cur.execute("SELECT DATABASE()")
            isolated=cur.fetchone()[0]=="signal_bot_test"
            if not isolated:
                pytest.skip("Requires isolated signal_bot_test")
        rows=[(uuid.uuid4().hex,0,symbol,*r[3:]) for r in parse_frame(frame(),NOW)]
        store_liquidation_observations(rows)
        store_liquidation_observations(rows)
        assert len(recent_liquidation_observations(symbol,NOW))==2
        assert recent_liquidation_observations(symbol,NOW-1)==[]
    finally:
        if isolated:
            with conn.cursor() as cur:
                cur.execute("DELETE FROM news_liquidation_observations WHERE symbol=%s",(symbol,))
                conn.commit()
        conn.close()
