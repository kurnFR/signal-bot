from copy import deepcopy
from unittest.mock import Mock
from ai.news_market_provenance import capture_read,reconcile_read
from db.news_market_reconciliation import _compare

D=60000
START=1800000000000
def bars():
    return [{"open_time":START+i*D,"close_time":START+(i+1)*D-1,
             "open":100,"high":105,"low":95,"close":102,"volume":1000+i,"is_closed":1} for i in range(3)]

def receipt(rows=None,kind="initial_context"):
    return capture_read(bars() if rows is None else rows,"BTCUSDT","spot","1m",START+3*D,kind=kind)

def test_record_exact_read_and_detect_revisions():
    saved=receipt()
    assert saved["status"]=="recorded_read"
    assert saved["source_ingestion_time_known"] is False
    assert len(saved["receipt_sha256"])==64
    assert reconcile_read(saved,bars())["status"]=="matches_recorded_read"
    current=bars()
    current[0]["volume"]=1234
    current.pop(2)
    result=reconcile_read(saved,current)
    assert result["status"]=="different_or_missing"
    assert result["changed"]==[{"open_time":START,"fields":["volume"]}]
    assert result["missing"]==[START+2*D]
    assert saved["bars"][0]["volume"]==1000
    assert result["execution_authorized"] is False

def test_receipt_rejects_gap_forming_future_bad_geometry_and_nan():
    for field,value in (("is_closed",0),("close_time",START+10*D),("high",90),("volume",float("nan"))):
        rows=bars()
        rows[0][field]=value
        assert receipt(rows)["status"]=="invalid_or_incomplete_read"
    assert receipt([bars()[0],bars()[2]])["status"]=="invalid_or_incomplete_read"
    assert receipt(bars()[:2],kind="reaction")["status"]=="invalid_or_incomplete_read"

def test_corrupted_receipt_cannot_query_market():
    saved=receipt()
    saved["bars"][0]["close"]=103
    assert reconcile_read(saved,bars())["status"]=="receipt_integrity_failure"
    cur=Mock()
    assert _compare(cur,saved,"BTCUSDT","spot","1m","initial_context")["status"]=="receipt_integrity_failure"
    cur.execute.assert_not_called()
    assert _compare(cur,receipt(),"ETHUSDT","spot","1m","initial_context")["status"]=="receipt_scope_mismatch"
    cur.execute.assert_not_called()

def test_reaction_only_compares_inputs_actually_used():
    saved=receipt(kind="reaction")
    current=bars()
    current[0]["volume"]=5
    assert reconcile_read(saved,current)["status"]=="matches_recorded_read"
    current[2]["close"]=99
    assert reconcile_read(saved,current)["changed"]==[{"open_time":START+2*D,"fields":["close"]}]
    assert reconcile_read(None,current)["status"]=="receipt_unavailable"
