from dataclasses import asdict
from datetime import datetime, timezone, timedelta
from unittest.mock import Mock, patch
import pytest
from ai.news_confirmation_backtest import ResearchSettings, STRATEGY_NAME
from ai.news_confirmation_validation import build_protocol,evaluate_protocol,canonical,engine_fingerprint

NOW=datetime(2026,12,4,5,43,1,123456,tzinfo=timezone.utc)
FINGERPRINT="a"*64
POLICY={"min_test_trades":30,"min_profit_factor":1.2}

def development(**changes):
    return {"id":42,"report_sha256":"b"*64,"saved_at":"2026-12-03T00:01:00Z",
            "report":{"strategy_name":STRATEGY_NAME,"promotion_eligible":False,"execution_authorized":False,
            "sample_complete":True,"truncated":False,"halted_on_incomplete_trade":False,
            "closed_trades":10,"end_at":"2026-12-03T00:00:00Z","symbol":"BTCUSDT","market":"spot",
            "timeframe":"15m","settings":asdict(ResearchSettings()),**changes}}

def protocol():
    return build_protocol(development(),POLICY,NOW,7,FINGERPRINT)

def result_for(p,**changes):
    return {"strategy_name":STRATEGY_NAME,"execution_authorized":False,"promotion_eligible":False,
            **{k:p[k] for k in ("symbol","market","timeframe","settings","evaluation_limit","start_at","end_at")},
            "sample_complete":True,"truncated":False,"halted_on_incomplete_trade":False,
            "closed_trades":30,"profit_factor":1.5,"net_pnl_after_recorded_costs":100,**changes}

def test_registration_locks_exact_settings_future_window_and_thresholds():
    p=protocol()
    assert p["registered_at"]==NOW.isoformat()
    assert p["start_at"]=="2026-12-05T00:00:00+00:00"
    assert p["end_at"]=="2026-12-12T00:00:00+00:00"
    assert p["settings"]==development()["report"]["settings"]
    assert p["thresholds"]==POLICY
    assert p["evaluation_limit"]==100
    assert p["engine_sha256"]==FINGERPRINT
    assert canonical(p)==canonical(dict(reversed(list(p.items()))))
    assert len(engine_fingerprint())==64

@pytest.mark.parametrize("change",[{"sample_complete":False},{"closed_trades":0},{"truncated":True},
    {"end_at":"2026-12-04T06:00:00Z"},{"promotion_eligible":True},{"symbol":"BTC/USDT"}])
def test_registration_rejects_ineligible_development(change):
    with pytest.raises(ValueError):
        build_protocol(development(**change),POLICY,NOW,7,FINGERPRINT)

def test_reject_policy_beyond_sample_bound():
    with pytest.raises(ValueError):
        build_protocol(development(),{"min_test_trades":101,"min_profit_factor":1.2},NOW,7,FINGERPRINT)

def test_no_early_or_changed_engine_computation():
    p=protocol()
    run=Mock()
    end=datetime.fromisoformat(p["end_at"])
    with pytest.raises(ValueError,match="not ended"):
        evaluate_protocol(p,end-timedelta(microseconds=1),FINGERPRINT,run)
    with pytest.raises(ValueError,match="changed"):
        evaluate_protocol(p,end,"c"*64,run)
    run.assert_not_called()

def test_finalization_uses_locked_settings_and_never_promotes():
    p=protocol()
    end=datetime.fromisoformat(p["end_at"])
    run=Mock(return_value=result_for(p))
    result=evaluate_protocol(p,end,FINGERPRINT,run)
    run.assert_called_once_with("BTCUSDT","spot","15m",end,7,100,ResearchSettings())
    assert result["status"]=="diagnostic_pass"
    assert result["protocol_sha256"]==canonical(p)[1]
    assert result["promotion_eligible"] is False
    assert result["execution_authorized"] is False
    assert result["untouched_holdout_proven"] is False
    run.return_value=result_for(p,closed_trades=0,profit_factor=None,net_pnl_after_recorded_costs=None)
    assert evaluate_protocol(p,end,FINGERPRINT,run)["status"]=="diagnostic_fail"
    run.return_value=result_for(p,settings={"stop_atr":3})
    with pytest.raises(ValueError,match="does not match"):
        evaluate_protocol(p,end,FINGERPRINT,run)

def test_role_boundary_and_strict_request():
    from fastapi.testclient import TestClient
    from web.app import app
    from web.routes import news_routes as routes
    viewer={"id":8,"username":"viewer","role":"viewer","must_change_password":0,"is_active":1}
    admin={**viewer,"role":"admin"}
    client=TestClient(app,raise_server_exceptions=False)
    base="/api/news/confirmation-validation"
    assert client.post(base,json={"development_run_id":42,"days":7}).status_code==401
    with patch("web.app.authenticate_request",return_value=viewer),patch.object(routes,"register_plan") as register:
        assert client.post(base,json={"development_run_id":42,"days":7}).status_code==403
        register.assert_not_called()
    with patch("web.app.authenticate_request",return_value=admin),patch("web.auth.authenticate_request",return_value=admin), \
         patch("web.app.check_compute_rate_limit",return_value=(True,0)),patch.object(routes,"register_plan") as register:
        assert client.post(base,json={"development_run_id":42,"days":7,"start_at":"2020-01-01"}).status_code==422
        register.assert_not_called()

def test_mariadb_registration_is_immutable_and_cannot_finalize_early():
    import uuid
    from db.db import get_pool
    from db.news_confirmation_research import save_research_report
    from db import news_confirmation_validation as store
    try:
        conn=get_pool().get_connection()
    except Exception:
        pytest.skip("MariaDB unavailable")
    symbol="ZZVAL"+uuid.uuid4().hex[:10].upper()
    isolated=False
    run_id=None
    try:
        with conn.cursor() as cur:
            cur.execute("SELECT DATABASE()")
            isolated=cur.fetchone()[0]=="signal_bot_test"
            if not isolated:
                pytest.skip("Requires isolated signal_bot_test")
        report={**development(symbol=symbol)["report"],"scope":"single_stream_confirmation_research","cutoff_ms":1704067200000,
                "end_at":"2024-01-01T00:00:00Z"}
        run_id=save_research_report(report,1)["id"]
        with patch.object(store,"get_strategy_auto_promotion_policy",return_value=POLICY):
            first=store.register_plan(run_id,7,1)
            assert store.register_plan(run_id,7,2)==first
            with pytest.raises(store.ValidationConflict):
                store.register_plan(run_id,8,2)
        assert store.get_plan(first["id"])==first
        with patch.object(store,"run_backtest") as run:
            with pytest.raises(ValueError,match="not ended"):
                store.finalize_plan(first["id"],1)
            run.assert_not_called()
    finally:
        if isolated and run_id is not None:
            with conn.cursor() as cur:
                cur.execute("DELETE FROM news_confirmation_validation_plans WHERE development_run_id=%s",(run_id,))
                cur.execute("DELETE FROM news_confirmation_research_runs WHERE id=%s",(run_id,))
                conn.commit()
        conn.close()
