"""Versioned deterministic context fusion, not a probability or claim verifier.

Evidence families have different scopes and clocks. Never add them into a
confidence score, vote on causality, or turn incomplete observations into zero.
"""
import math
from ai.news_risk import risk_categories

RULESET = "news_evidence_fusion_v1"

def _object(value):
    return value if isinstance(value,dict) else {}

def _number(value):
    if type(value) not in (int,float):
        return None
    try:
        return float(value) if math.isfinite(value) else None
    except OverflowError:
        return None

def _sign(value):
    n = _number(value)
    return "unknown" if n is None else "up" if n>0 else "down" if n<0 else "flat"

def fuse_evidence(events, context):
    ctx = _object(context)
    price = _number(ctx.get("return_1_candle_pct"))
    move = _number(ctx.get("absolute_move_atr"))
    volume = _number(ctx.get("relative_volume_20_median"))
    oi = _number(ctx.get("oi_change_1h_pct"))
    funding = _number(ctx.get("settled_funding_rate"))
    market_valid = (price is not None and move is not None and move>=0 and price>-100
                    and (price==0)==(move==0))
    price_direction = _sign(price) if market_valid else "unknown"
    price_shock = move>=2 if market_valid else None
    volume_shock = volume>=3 if volume is not None and volume>=0 else None
    oi_direction = _sign(oi) if oi is not None and oi>=-100 else "unknown"
    categories = sorted({kind for event in events if isinstance(event,dict)
                         and isinstance(event.get("headline"),str)
                         for kind in risk_categories(event["headline"])})
    # Unique archived publication IDs only; a match does not verify a claim.
    references = set()
    for event in events:
        if not isinstance(event,dict):
            continue
        matches=event.get("primary_matches")
        if not isinstance(matches,list):
            continue
        for match in matches:
            if (isinstance(match,dict) and match.get("match")=="reference_and_title"
                    and type(match.get("publication_id")) is int and match["publication_id"]>0):
                references.add(match["publication_id"])
    etf = _object(ctx.get("etf_evidence"))
    etf_sign = _sign(etf.get("net_flow_usd")) if etf.get("status")=="provider_reported" else "unknown"
    liq = _object(ctx.get("liquidation_evidence"))
    whale = _object(ctx.get("whale_evidence"))
    long_count,short_count = liq.get("long_records"),liq.get("short_records")
    liquidation_sides = []
    if liq.get("status")=="partial_observations":
        for side,count in (("long",long_count),("short",short_count)):
            if type(count) is int and count>0:
                liquidation_sides.append(side)
    whale_groups = _object(whale.get("groups"))
    transfer_classes = sorted(k for k in ("to_labelled_exchange","from_labelled_exchange",
                           "same_exchange","exchange_to_exchange","ambiguous","unclassified")
                           if whale.get("status")=="partial_observations"
                           and type(_object(whale_groups.get(k)).get("count")) is int
                           and whale_groups[k]["count"]>0)
    observations=[]
    if price_shock is True: observations.append("material_price_move")
    if volume_shock is True: observations.append("unusual_volume")
    if oi_direction=="down": observations.append("open_interest_declined")
    if liquidation_sides: observations.append("exchange_reported_liquidations")
    if etf_sign in ("up","down"): observations.append("reported_etf_inflow" if etf_sign=="up" else "reported_etf_outflow")
    if transfer_classes: observations.append("provider_labelled_whale_transfers")
    # OI and liquidations are context only. Their coexistence is not causation
    # and neither incomplete side counts nor ETF flows can determine a trade.
    if not market_valid:
        state="market_context_unavailable"
    elif price_shock and volume_shock:
        state="price_and_volume_shock"
    elif price_shock:
        state="price_shock"
    elif volume_shock:
        state="volume_watch"
    elif volume_shock is None:
        state="partial_market_context"
    else:
        state="no_shock_observed"
    return {"ruleset":RULESET,"market_state":state,"price_direction":price_direction,
            "price_shock":price_shock,"volume_shock":volume_shock,
            "open_interest_direction":oi_direction,"funding_sign":_sign(funding),
            "etf_reported_flow_direction":etf_sign,"etf_newer_day_unknown":etf.get("newer_unknown_day") is True,
            "liquidation_position_sides_observed":liquidation_sides,
            "whale_transfer_classes_observed":transfer_classes,
            "headline_risk_candidates":categories,"exact_primary_reference_count":len(references),
            "observations":observations,"claim_verified":False,
            "causal_link_established":False,"execution_authorized":False}

def assess_reaction(fusion, model, reaction, minimum_confidence, evaluated_ms, observed_ms, timeframe):
    """Research eligibility only; never use a stale retrospective observation as an entry."""
    from ai.news_reaction import duration_ms
    fusion,model,reaction = map(_object,(fusion,model,reaction))
    result={"ruleset":RULESET,"status":"not_eligible","reasons":[],
            "execution_authorized":False,"claim_verified":False,
            "point_in_time_candle_availability_proven":False}
    reasons=result["reasons"]
    if fusion.get("ruleset")!=RULESET:
        reasons.append("missing_versioned_fusion")
    if (fusion.get("market_state") not in ("price_and_volume_shock","price_shock","volume_watch","no_shock_observed")
            or type(fusion.get("price_shock")) is not bool or type(fusion.get("volume_shock")) is not bool):
        reasons.append("incomplete_initial_market_context")
    confidence=model.get("confidence")
    bias=model.get("bias")
    if (bias not in ("long","short") or type(confidence) is not int or
            type(minimum_confidence) is not int or not 0<=minimum_confidence<=confidence<=100):
        reasons.append("model_threshold_not_met")
    move=_number(reaction.get("move_atr"))
    direction="up" if bias=="long" else "down"
    if (reaction.get("status")!="aligned" or reaction.get("direction")!=direction
            or move is None or (move<1 if direction=="up" else move>-1)):
        reasons.append("reaction_not_aligned")
    duration=duration_ms(timeframe)
    first,last=reaction.get("first_open_ms"),reaction.get("last_close_ms")
    if (not duration or any(type(x) is not int for x in (evaluated_ms,observed_ms,first,last))
            or not evaluated_ms<=first<evaluated_ms+duration
            or (timeframe.endswith(("m","h","d")) and first%duration!=0)
            or last not in (first+3*duration-1,first+3*duration)
            or observed_ms<evaluated_ms+4*duration+min(120000,duration//4)
            or observed_ms>evaluated_ms+4*duration+min(120000,duration//4)+120000):
        reasons.append("reaction_window_invalid_or_late")
    if not reasons:
        result["status"]="aligned_research_candidate"
    return result
