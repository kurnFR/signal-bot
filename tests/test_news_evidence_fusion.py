"""Synthetic regression fixtures, not measured trading performance."""
import pytest
from ai.news_evidence_fusion import fuse_evidence, assess_reaction, RULESET

EVAL=1800000001000
D=60000
DUE=EVAL+4*D+15000
FIRST=((EVAL+D-1)//D)*D
CTX={"return_1_candle_pct":-4.5,"absolute_move_atr":2.5,
     "relative_volume_20_median":3.5,"oi_change_1h_pct":-2,
     "settled_funding_rate":0.0001,
     "etf_evidence":{"status":"provider_reported","net_flow_usd":1000000,"newer_unknown_day":True},
     "liquidation_evidence":{"status":"partial_observations","long_records":3,"short_records":1},
     "whale_evidence":{"status":"partial_observations","groups":{"to_labelled_exchange":{"count":1}}}}
EVENT={"headline":"Bitcoin quantum concerns","primary_matches":[
    {"publication_id":1,"match":"reference_and_title"},
    {"publication_id":2,"match":"title_only"}]}
MODEL={"bias":"short","confidence":90}
REACTION={"status":"aligned","direction":"down","move_atr":-1.5,
          "first_open_ms":FIRST,"last_close_ms":FIRST+3*D-1}

def test_fusion_keeps_distinct_clocks_and_evidence_semantics():
    result=fuse_evidence([EVENT,EVENT],CTX)
    assert result["ruleset"]==RULESET
    assert result["market_state"]=="price_and_volume_shock"
    assert result["price_direction"]=="down"
    assert result["open_interest_direction"]=="down"
    assert result["etf_reported_flow_direction"]=="up"
    assert result["etf_newer_day_unknown"] is True
    assert result["liquidation_position_sides_observed"]==["long","short"]
    assert result["whale_transfer_classes_observed"]==["to_labelled_exchange"]
    assert result["exact_primary_reference_count"]==1
    assert result["headline_risk_candidates"]==["cryptography"]
    assert result["claim_verified"] is False
    assert result["causal_link_established"] is False
    assert result["execution_authorized"] is False
    assert "confidence" not in result

def test_unknown_and_stale_not_negative_or_zero():
    result=fuse_evidence([],{"etf_evidence":{"status":"stale_poll","net_flow_usd":-1000},
       "liquidation_evidence":{"status":"sample_limit_exceeded","long_records":10}})
    assert result["market_state"]=="market_context_unavailable"
    assert result["price_shock"] is None and result["volume_shock"] is None
    assert result["etf_reported_flow_direction"]=="unknown"
    assert result["liquidation_position_sides_observed"]==[]
    assert fuse_evidence([],{"return_1_candle_pct":0,"absolute_move_atr":0,
          "relative_volume_20_median":3})["market_state"]=="volume_watch"

@pytest.mark.parametrize("value",[float("nan"),float("inf"),True,"2",None])
def test_invalid_market_number(value):
    assert fuse_evidence([],{**CTX,"absolute_move_atr":value})["market_state"]=="market_context_unavailable"

def test_aligned_research_candidate_never_authorizes_trade():
    result=assess_reaction(fuse_evidence([EVENT],CTX),MODEL,REACTION,75,EVAL,DUE,"1m")
    assert result["status"]=="aligned_research_candidate"
    assert result["reasons"]==[]
    assert result["execution_authorized"] is False
    assert result["claim_verified"] is False
    assert result["point_in_time_candle_availability_proven"] is False

@pytest.mark.parametrize("model,reaction,observed,reason",[
    ({"bias":"short","confidence":74},REACTION,DUE,"model_threshold_not_met"),
    ({"bias":"neutral","confidence":100},REACTION,DUE,"model_threshold_not_met"),
    ({"bias":"short","confidence":True},REACTION,DUE,"model_threshold_not_met"),
    (MODEL,{**REACTION,"direction":"up"},DUE,"reaction_not_aligned"),
    (MODEL,{**REACTION,"move_atr":-0.99},DUE,"reaction_not_aligned"),
    (MODEL,REACTION,DUE-1,"reaction_window_invalid_or_late"),
    (MODEL,REACTION,DUE+120001,"reaction_window_invalid_or_late"),
    (MODEL,{**REACTION,"first_open_ms":FIRST-1,"last_close_ms":FIRST+3*D-2},DUE,"reaction_window_invalid_or_late"),
])
def test_research_candidate_fail_closed(model,reaction,observed,reason):
    result=assess_reaction(fuse_evidence([],CTX),model,reaction,75,EVAL,observed,"1m")
    assert result["status"]=="not_eligible"
    assert reason in result["reasons"]

def test_legacy_and_unknown_volume_not_eligible():
    assert "missing_versioned_fusion" in assess_reaction({},MODEL,REACTION,75,EVAL,DUE,"1m")["reasons"]
    partial=fuse_evidence([],{**CTX,"relative_volume_20_median":None})
    assert "incomplete_initial_market_context" in assess_reaction(partial,MODEL,REACTION,75,EVAL,DUE,"1m")["reasons"]
