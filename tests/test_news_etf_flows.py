from datetime import date, datetime, timezone
from decimal import Decimal
from unittest.mock import MagicMock
import pytest
from collectors.news_etf_flows import parse_flows, fetch_flows, URL
from ai.news_etf_evidence import summarize_etf_flows

NOW=int(datetime(2026,12,4,15,tzinfo=timezone.utc).timestamp()*1000)
DAY=date(2026,12,3)
def payload(*rows):
    return {"code":0,"data":list(rows)}
def row(day="2026-12-03",amount=-12000000):
    return {"date":day,"total_net_inflow":amount,"total_net_assets":99999999}
def evidence(rows):
    return [dict(zip(("asset","trading_day","received_ms","net_flow_usd"),r)) for r in rows]

def test_signed_net_flow_and_current_day_unknown():
    rows=parse_flows(payload(row("2026-12-04",99),row()),"BTC",NOW)
    assert rows[0][3] is None
    result=summarize_etf_flows("BTC",evidence(rows),NOW)
    assert result["net_flow_usd"]==-12000000
    assert result["trading_day"]=="2026-12-03"
    assert result["newer_unknown_day"] is True
    assert result["independently_verified"] is False
    assert result["execution_authorized"] is False

@pytest.mark.parametrize("amount",[None,0,Decimal("12.34567890")])
def test_null_zero_and_decimal(amount):
    rows=parse_flows(payload(row(amount=amount)),"ETH",NOW)
    assert rows[0][3]==amount
    result=summarize_etf_flows("ETH",evidence(rows),NOW)
    assert result["net_flow_usd"]==(float(amount) if amount is not None else None)

@pytest.mark.parametrize("amount",[True,"2",float("nan"),float("inf"),Decimal("1e22"),Decimal("0.123456789")])
def test_invalid_amount_rejected(amount):
    with pytest.raises(ValueError):
        parse_flows(payload(row(amount=amount)),"BTC",NOW)

@pytest.mark.parametrize("day",["2026-12-05","2026-12-06","2026-11-01","20261203","not-a-date"])
def test_invalid_day(day):
    with pytest.raises(ValueError):
        parse_flows(payload(row(day)),"BTC",NOW)

def test_duplicate_date_and_bad_response():
    with pytest.raises(ValueError):
        parse_flows(payload(row(),row()),"BTC",NOW)
    with pytest.raises(ValueError):
        parse_flows({"code":False,"data":[]},"BTC",NOW)

def test_stale_and_future_data_fail_closed():
    rows=evidence(parse_flows(payload(row()),"BTC",NOW))
    assert summarize_etf_flows("BTC",rows,NOW-1)["status"]=="invalid_observations"
    assert summarize_etf_flows("BTC",rows,NOW+3*3600000+1)["status"]=="stale_poll"
    assert summarize_etf_flows("DOGE",[] ,NOW)["status"]=="unsupported_asset"
    assert summarize_etf_flows("BTC",[],NOW)["net_flow_usd"] is None

def test_fixed_endpoint_redirect_rejected():
    session=MagicMock()
    response=session.get.return_value.__enter__.return_value
    response.status_code=302
    with pytest.raises(ValueError):
        fetch_flows("BTC","fixture-key",session)
    args=session.get.call_args
    assert args.args==(URL,)
    assert args.kwargs["allow_redirects"] is False
    assert args.kwargs["params"]=={"symbol":"BTC","country_code":"US","limit":10}
    assert args.kwargs["headers"]["x-soso-api-key"]=="fixture-key"
    response.iter_content.assert_not_called()

def test_latest_batch_and_revisions_on_isolated_database():
    from db.db import get_pool
    from db.news_etf_flows import store_etf_flows,latest_etf_flows
    try:
        conn=get_pool().get_connection()
    except Exception:
        pytest.skip("MariaDB unavailable")
    # Use fixed far-future timestamps so fixture rows never replace real history.
    base=4000000000000
    isolated=False
    try:
        with conn.cursor() as cur:
            cur.execute("SELECT DATABASE()")
            isolated=cur.fetchone()[0]=="signal_bot_test"
            if not isolated:
                pytest.skip("Requires isolated signal_bot_test")
            cur.execute("SELECT COUNT(*) FROM news_etf_flow_observations WHERE received_ms>=%s",(base,))
            assert cur.fetchone()[0]==0
        store_etf_flows([("BTC",DAY,base,Decimal("-10"))])
        store_etf_flows([("BTC",DAY,base,Decimal("-10"))])
        store_etf_flows([("BTC",DAY,base+1,None)])
        store_etf_flows([("BTC",DAY,base+2,Decimal("20"))])
        assert latest_etf_flows("BTC",base)[0]["net_flow_usd"]==Decimal("-10")
        assert latest_etf_flows("BTC",base+1)[0]["net_flow_usd"] is None
        assert latest_etf_flows("BTC",base+2)[0]["net_flow_usd"]==Decimal("20")
        assert len(latest_etf_flows("BTC",base))==1
    finally:
        if isolated:
            with conn.cursor() as cur:
                cur.execute("DELETE FROM news_etf_flow_observations WHERE received_ms BETWEEN %s AND %s",(base,base+2))
                conn.commit()
        conn.close()
