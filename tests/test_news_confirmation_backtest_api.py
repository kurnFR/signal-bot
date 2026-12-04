from datetime import datetime, timezone
from unittest.mock import Mock, patch

import pytest
from fastapi.testclient import TestClient
from web.app import app, _role_allowed
from web.routes import news_routes as routes
from ai import backtest_news_confirmation as service
from ai.news_confirmation_backtest import ResearchSettings

PATH="/api/news/confirmation-backtest"
BODY={"symbol":"BTCUSDT","market":"futures","timeframe":"15m","as_of":"2026-01-01T00:00:00.001Z"}
def user(role):
    return {"id":1,"username":"researcher","role":role,"must_change_password":0,"is_active":1}

def test_compute_boundary_roles_and_method():
    assert not _role_allowed("POST",PATH,"viewer")
    assert _role_allowed("POST",PATH,"trader")
    assert _role_allowed("POST",PATH,"admin")
    assert not _role_allowed("GET",PATH,"admin")
    assert not _role_allowed("DELETE",PATH,"admin")

def test_api_denies_unauthenticated_and_viewer():
    client=TestClient(app,raise_server_exceptions=False)
    assert client.post(PATH,json=BODY).status_code==401
    with patch("web.app.authenticate_request",return_value=user("viewer")):
        assert client.post(PATH,json=BODY).status_code==403

@pytest.mark.parametrize("role",["admin","trader"])
def test_api_runs_read_only_service_with_accounting_defaults(role):
    identity=user(role)
    client=TestClient(app,raise_server_exceptions=False)
    with patch("web.app.authenticate_request",return_value=identity), \
         patch("web.auth.authenticate_request",return_value=identity), \
         patch("web.app.check_compute_rate_limit",return_value=(True,0)) as rate, \
         patch.object(routes,"run_backtest",return_value={"scope":"single_stream_confirmation_research","execution_authorized":False}) as run:
        response=client.post(PATH,json=BODY)
    assert response.status_code==200,response.text
    assert response.json()["execution_authorized"] is False
    assert rate.call_count==1
    args=run.call_args.args
    assert args[:3]==("BTCUSDT","futures","15m")
    assert args[3]==datetime(2026,1,1,0,0,0,1000,tzinfo=timezone.utc)
    assert args[4:6]==(7,100)
    assert args[6].fee_rate==routes.BACKTEST_FEE_PCT
    assert args[6].slippage_rate==routes.BACKTEST_SLIPPAGE_PCT

@pytest.mark.parametrize("extra",[
    {"days":31},{"limit":101},{"risk_pct":True},{"max_hold_bars":101},
    {"fee_rate":-1},{"initial_equity":0},{"timeframe":"1w"},
    {"as_of":"2026-01-01T00:00:00.000"},{"as_of":"2099-01-01T00:00:00Z"},
    {"symbol":"BTC/USDT"},{"execute":True},
])
def test_invalid_parameters_never_reach_service(extra):
    identity=user("trader")
    with patch("web.app.authenticate_request",return_value=identity), \
         patch("web.auth.authenticate_request",return_value=identity), \
         patch("web.app.check_compute_rate_limit",return_value=(True,0)), \
         patch.object(routes,"run_backtest") as run:
        response=TestClient(app,raise_server_exceptions=False).post(PATH,json={**BODY,**extra})
    assert response.status_code==422,response.text
    run.assert_not_called()

def test_busy_and_rate_limited_requests_do_not_run():
    identity=user("admin")
    client=TestClient(app,raise_server_exceptions=False)
    with patch("web.app.authenticate_request",return_value=identity), \
         patch("web.auth.authenticate_request",return_value=identity), \
         patch("web.app.check_compute_rate_limit",return_value=(False,12)), \
         patch.object(routes,"run_backtest") as run:
        assert client.post(PATH,json=BODY).status_code==429
        run.assert_not_called()
    assert routes._research_slot.acquire(blocking=False)
    try:
        with patch("web.app.authenticate_request",return_value=identity), \
             patch("web.auth.authenticate_request",return_value=identity), \
             patch("web.app.check_compute_rate_limit",return_value=(True,0)), \
             patch.object(routes,"run_backtest") as run:
            assert client.post(PATH,json=BODY).status_code==429
            run.assert_not_called()
    finally:
        routes._research_slot.release()

def test_backend_failure_releases_slot_and_does_not_expose_details():
    identity=user("admin")
    with patch("web.app.authenticate_request",return_value=identity), \
         patch("web.auth.authenticate_request",return_value=identity), \
         patch("web.app.check_compute_rate_limit",return_value=(True,0)), \
         patch.object(routes,"run_backtest",side_effect=RuntimeError("private connection details")):
        response=TestClient(app,raise_server_exceptions=False).post(PATH,json=BODY)
    assert response.status_code==503
    assert "private connection details" not in response.text
    assert routes._research_slot.acquire(blocking=False)
    routes._research_slot.release()

def test_service_scope_and_cutoff_shared_with_cli(monkeypatch):
    load=Mock(return_value=[])
    funding=Mock(return_value=[])
    monkeypatch.setattr(service,"load_watches",load)
    monkeypatch.setattr(service,"fetch_settled_funding_events",funding)
    cutoff=datetime(2026,1,1,0,0,0,1000,tzinfo=timezone.utc)
    result=service.run_backtest("btcusdt","spot","15m",cutoff,7,100,ResearchSettings())
    assert result["cutoff_ms"]==1767225600001
    assert result["closed_trades"]==0 and result["net_pnl_after_recorded_costs"] is None
    load.assert_called_once_with("BTCUSDT","spot","15m",cutoff,7,100)
    funding.assert_not_called()
    with pytest.raises(ValueError):
        service.run_backtest("BTCUSDT","spot","15m",cutoff,91,100,ResearchSettings())
    assert load.call_count==1
