from fastapi import FastAPI
from fastapi.testclient import TestClient
from web.routes import news_routes

def test_risk_read_route_filters_and_pagination(monkeypatch):
    calls = []
    def fetch(*args):
        calls.append(args)
        return {"evaluations": [], "next_before_id": None}
    monkeypatch.setattr(news_routes, "get_recent_news_risk_evaluations", fetch)
    app = FastAPI()
    app.include_router(news_routes.router)
    client = TestClient(app)
    response = client.get("/api/news/risk-evaluations?limit=10&symbol=BTCUSDT&status=watch_only&before_id=42")
    assert response.status_code == 200
    assert response.json() == {"evaluations": [], "next_before_id": None}
    assert calls == [(10, "BTCUSDT", "watch_only", 42)]
    for params in ("limit=101", "limit=0", "status=approved", "before_id=0", "symbol=BTC%2FUSDT"):
        assert client.get("/api/news/risk-evaluations?" + params).status_code == 422
    assert len(calls) == 1

def test_risk_read_route_fails_without_leaking_database_errors(monkeypatch):
    def fail(*args):
        raise RuntimeError("private database error")
    monkeypatch.setattr(news_routes, "get_recent_news_risk_evaluations", fail)
    app = FastAPI()
    app.include_router(news_routes.router)
    response = TestClient(app).get("/api/news/risk-evaluations")
    assert response.status_code == 500
    assert "private database error" not in response.text

def test_risk_endpoint_rbac_is_read_only():
    from web.app import _role_allowed
    for role in ("viewer", "trader", "admin"):
        assert _role_allowed("GET", "/api/news/risk-evaluations", role)
        assert not _role_allowed("POST", "/api/news/risk-evaluations", role)
        assert not _role_allowed("DELETE", "/api/news/risk-evaluations", role)
