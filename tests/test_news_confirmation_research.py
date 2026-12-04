"""History is immutable, bounded, server-generated and non-promotable."""
from datetime import datetime, timezone
from unittest.mock import patch
import uuid
import pytest
from fastapi.testclient import TestClient
from ai.news_confirmation_backtest import ResearchSettings, run_research, STRATEGY_NAME
from db import news_confirmation_research as store
from web.app import app
from web.routes import news_routes as routes

def report(symbol="BTCUSDT"):
    return run_research([],symbol,"spot","15m",1767225600001,lambda *args:[],ResearchSettings(),100)

def test_report_hash_is_canonical_and_rejects_promotion():
    item=report()
    raw,digest=store._encode(item)
    assert len(digest)==64
    assert store._encode(dict(reversed(list(item.items()))))==(raw,digest)
    assert store._encode({**item,"cutoff_ms":item["cutoff_ms"]+1})[1]!=digest
    for change in ({"promotion_eligible":True},{"execution_authorized":True},{"strategy_name":"news_ai_overlay"},{"scope":"other"}):
        with pytest.raises(ValueError):
            store._encode({**item,**change})

def test_server_report_only_saved_when_explicitly_requested():
    actor={"id":7,"username":"researcher","role":"trader","must_change_password":0,"is_active":1}
    payload={"symbol":"BTCUSDT","market":"spot","timeframe":"15m","as_of":"2026-01-01T00:00:00.001Z"}
    value=report()
    saved={"id":12,"report_sha256":"a"*64,"promotion_eligible":False}
    with patch("web.app.authenticate_request",return_value=actor), \
         patch("web.auth.authenticate_request",return_value=actor), \
         patch("web.app.check_compute_rate_limit",return_value=(True,0)), \
         patch.object(routes,"run_backtest",return_value=value), \
         patch.object(routes,"save_research_report",return_value=saved) as save, \
         patch("web.route_audit.log_audit") as audit:
        client=TestClient(app,raise_server_exceptions=False)
        assert client.post("/api/news/confirmation-backtest",json=payload).status_code==200
        save.assert_not_called()
        audit.assert_not_called()
        res=client.post("/api/news/confirmation-backtest",json={**payload,"save_result":True})
        assert res.status_code==200,res.text
        assert res.json()["saved_run"]==saved
        save.assert_called_once_with(value,7)
        assert audit.call_args.args[0]=="NEWS_CONFIRMATION_RESEARCH_SAVED"
        assert audit.call_args.args[3]["promotion_eligible"] is False
        assert client.post("/api/news/confirmation-backtest",json={**payload,"report":value}).status_code==422
        assert save.call_count==1

def test_history_viewer_can_read_but_not_save_and_missing_run_is_404():
    actor={"id":8,"username":"viewer","role":"viewer","must_change_password":0,"is_active":1}
    with patch("web.app.authenticate_request",return_value=actor), \
         patch.object(routes,"list_research_reports",return_value={"runs":[],"next_before_id":None}) as listing, \
         patch.object(routes,"get_research_report",side_effect=LookupError):
        client=TestClient(app,raise_server_exceptions=False)
        assert client.get("/api/news/confirmation-history?limit=20&symbol=BTCUSDT").status_code==200
        listing.assert_called_once_with("BTCUSDT",None,20)
        assert client.get("/api/news/confirmation-history/123").status_code==404
        assert client.post("/api/news/confirmation-backtest",json={}).status_code==403

def test_mariadb_history_dedup_and_integrity():
    from db.db import get_pool
    try:
        conn=get_pool().get_connection()
    except Exception:
        pytest.skip("MariaDB unavailable")
    isolated=False
    symbol="ZZRES"+uuid.uuid4().hex[:10].upper()
    try:
        with conn.cursor() as cur:
            cur.execute("SELECT DATABASE()")
            isolated=cur.fetchone()[0]=="signal_bot_test"
            if not isolated:
                pytest.skip("Requires isolated signal_bot_test")
        item=report(symbol)
        first=store.save_research_report(item,1)
        assert store.save_research_report(item,2)==first
        loaded=store.get_research_report(first["id"])
        assert loaded["report"]==item
        assert loaded["report_sha256"]==first["report_sha256"]
        page=store.list_research_reports(symbol)
        assert len(page["runs"])==1
        assert page["runs"][0]["closed_trades"]==0
        assert page["runs"][0]["net_pnl"] is None
        assert page["runs"][0]["sample_complete"] is True
        with conn.cursor() as cur:
            cur.execute("UPDATE news_confirmation_research_runs SET report=JSON_SET(report,'$.cutoff_ms',0) WHERE id=%s",(first["id"],))
            conn.commit()
        with pytest.raises(ValueError,match="integrity"):
            store.get_research_report(first["id"])
    finally:
        if isolated:
            with conn.cursor() as cur:
                cur.execute("DELETE FROM news_confirmation_research_runs WHERE symbol=%s",(symbol,))
                conn.commit()
        conn.close()
