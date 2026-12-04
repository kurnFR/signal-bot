from datetime import datetime,timezone
from ai.news_claim_verification import verify_publication_attribution,summarize_operator_reviews
from ai.news_promotion_readiness import assess_promotion_readiness
from ai.news_strategy_identity import RESEARCH_NAME

NOW=datetime(2026,12,3,12,tzinfo=timezone.utc)
URL="https://bitcoincore.org/en/2026/12/03/example/"
def event(title="Version 1.5 released",**changes):
    return {"category":"crypto_news","url":URL,"headline":title,"published_at":"2026-12-03T10:00:00Z",
            "primary_matches":[{"publication_id":1,"source":"bitcoin_core","scope":"bitcoin_core_software",
               "url":URL,"headline":"Version 1.5 released","published_at":"2026-12-03T10:00:00Z","retrieved_at":"2026-12-03T11:00:00Z"}],**changes}

def test_exact_archived_headline_only():
    result=verify_publication_attribution(event(),NOW)
    assert result["publication_attribution_confirmed"] is True
    assert result["publication_ids"]==[1]
    assert result["claim_verified"] is False and result["execution_authorized"] is False
    for title in ("Version 15 released","Version 1.5 not released","Version 1.5 released?"):
        result=verify_publication_attribution(event(title),NOW)
        assert result["status"]=="publication_headline_mismatch"
        assert result["publication_attribution_confirmed"] is False

def test_untrusted_reference_future_and_conflict():
    e=event()
    p=e["primary_matches"][0]
    for changes in ({"source":"unknown"},{"scope":"us_monetary_policy"},{"url":URL+"?different=1"},
                    {"retrieved_at":"2026-12-03T13:00:00Z"},{"publication_id":True}):
        assert verify_publication_attribution(event(primary_matches=[{**p,**changes}]),NOW)["status"]=="unverified"
    assert verify_publication_attribution(event(url=URL.replace("https:","http:")),NOW)["status"]=="unverified"
    result=verify_publication_attribution(event(primary_matches=[p,{**p,"publication_id":2,"headline":"Other headline"}]),NOW)
    assert result["status"]=="publication_metadata_conflict"
    assert result["publication_ids"]==[1,2]
    assert result["publication_attribution_confirmed"] is False

def test_reviews_never_vote_away_contradiction_or_merge_distinct_claims():
    rows=[{"id":i,"event_id":2,"claim_text":"Version 1.5 released","outcome":"supports"} for i in range(1,5)]
    rows+=[{"id":5,"event_id":2,"claim_text":"Version 1.5 released","outcome":"contradicts"},
           {"id":6,"event_id":2,"claim_text":"Version 15 released","outcome":"supports"},
           {"id":7,"event_id":3,"claim_text":"Version 1.5 released","outcome":"inconclusive"}]
    result=summarize_operator_reviews(rows)
    assert [x["status"] for x in result["claims"]]==["conflicting_attestations","operator_support_only","inconclusive"]
    assert result["claim_verified"] is False
    assert summarize_operator_reviews(rows*30)["status"]=="review_limit_exceeded"

def archive(id,start,end,ids,**changes):
    return {"id":id,"report":{"strategy_name":RESEARCH_NAME,"promotion_eligible":False,
        "execution_authorized":False,"symbol":"BTCUSDT","market":"futures","timeframe":"15m",
        "settings":{"stop_atr":2},"start_at":start,"end_at":end,"evaluation_ids":ids,
        "evaluations":len(ids),"sample_complete":True,"truncated":False,"halted_on_incomplete_trade":False,
        "closed_trades":30,"profit_factor":1.5,"net_pnl_after_recorded_costs":100,**changes}}

def test_even_passing_diagnostics_cannot_authorize_promotion():
    d=archive(1,"2026-10-01T00:00:00Z","2026-10-31T00:00:00Z",list(range(1,31)))
    v=archive(2,"2026-11-01T00:00:00Z","2026-11-30T00:00:00Z",list(range(31,61)))
    result=assess_promotion_readiness(d,v,{"min_test_trades":30,"min_profit_factor":1.2})
    assert all(result["checks"].values())
    assert result["status"]=="blocked"
    assert result["promotion_eligible"] is False and result["execution_authorized"] is False
    assert "untouched_holdout_not_proven" in result["mandatory_blockers"]
    assert "funding_coverage_not_proven" in result["mandatory_blockers"]

def test_overlapping_and_incomplete_runs_fail():
    d=archive(1,"2026-10-01T00:00:00Z","2026-11-02T00:00:00Z",[1])
    v=archive(2,"2026-11-01T00:00:00Z","2026-11-30T00:00:00Z",[1],
              sample_complete=False,closed_trades=1,profit_factor=None,net_pnl_after_recorded_costs=-1,settings={"stop_atr":3})
    result=assess_promotion_readiness(d,v,{"min_test_trades":30,"min_profit_factor":1.2})
    assert set(result["failed_checks"])=={"matching_settings","nonoverlapping_ordered_windows",
        "disjoint_evaluation_ids","complete_samples","minimum_validation_trades","validation_profit_factor","positive_validation_net_pnl"}


def test_readiness_endpoint_is_authenticated_and_never_mutates():
    from unittest.mock import patch
    from fastapi.testclient import TestClient
    from web.app import app
    from web.routes import news_routes as routes
    actor={"id":8,"username":"viewer","role":"viewer","must_change_password":0,"is_active":1}
    endpoint="/api/news/confirmation-promotion-review?development_run_id=1&validation_run_id=2"
    client=TestClient(app,raise_server_exceptions=False)
    assert client.get(endpoint).status_code==401
    d=archive(1,"2026-10-01T00:00:00Z","2026-10-31T00:00:00Z",[1])
    v=archive(2,"2026-11-01T00:00:00Z","2026-11-30T00:00:00Z",[2])
    with patch("web.app.authenticate_request",return_value=actor), \
         patch.object(routes,"get_research_report",side_effect=[d,v]) as load, \
         patch.object(routes,"get_strategy_auto_promotion_policy",return_value={"min_test_trades":30,"min_profit_factor":1.2}):
        res=client.get(endpoint)
        assert res.status_code==200,res.text
        assert res.json()["promotion_eligible"] is False
        assert res.json()["execution_authorized"] is False
        assert client.get(endpoint.replace("validation_run_id=2","validation_run_id=1")).status_code==422
        assert load.call_count==2
