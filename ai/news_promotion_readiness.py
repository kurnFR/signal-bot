"""Compare archived development and later evaluation windows for readiness.

This is a diagnostic review, not proof that a holdout was untouched. Neither
a good historical result nor operator attestations authorize promotion.
"""
import math
from ai.news_strategy_identity import RESEARCH_NAME
from ai.news_risk import utc_timestamp

def _num(value):
    if type(value) not in (int,float):
        return None
    try:
        return float(value) if math.isfinite(value) else None
    except OverflowError:
        return None

def assess_promotion_readiness(development, validation, policy):
    reasons=[]
    checks={}
    def check(name, passed):
        checks[name]=bool(passed)
        if not passed:
            reasons.append(name)
    d=development.get("report",{})
    v=validation.get("report",{})
    check("distinct_archived_runs",development.get("id")!=validation.get("id"))
    check("research_only_identity",all(x.get("strategy_name")==RESEARCH_NAME and
          x.get("promotion_eligible") is False and x.get("execution_authorized") is False for x in (d,v)))
    check("matching_scope",all(d.get(k) is not None and d.get(k)==v.get(k) for k in ("symbol","market","timeframe")))
    check("matching_settings",isinstance(d.get("settings"),dict) and bool(d["settings"]) and d["settings"]==v.get("settings"))
    ds,de,vs,ve=[utc_timestamp(x.get(k)) for x,k in ((d,"start_at"),(d,"end_at"),(v,"start_at"),(v,"end_at"))]
    check("nonoverlapping_ordered_windows",all(t is not None for t in (ds,de,vs,ve)) and ds<de<vs<ve)
    di,vi=d.get("evaluation_ids"),v.get("evaluation_ids")
    valid_ids=lambda ids: isinstance(ids,list) and all(type(i) is int and i>0 for i in ids) and len(ids)==len(set(ids))
    check("disjoint_evaluation_ids",valid_ids(di) and valid_ids(vi) and
          len(di)==d.get("evaluations") and len(vi)==v.get("evaluations") and not set(di).intersection(vi))
    check("complete_samples",all(x.get("sample_complete") is True and x.get("truncated") is False and
          x.get("halted_on_incomplete_trade") is False for x in (d,v)))
    n=policy.get("min_test_trades")
    pf=_num(policy.get("min_profit_factor"))
    check("valid_shared_thresholds",type(n) is int and 30<=n<=10000 and pf is not None and 1<=pf<=10)
    trades=v.get("closed_trades")
    check("minimum_validation_trades",type(n) is int and n>=30 and type(trades) is int and trades>=n)
    factor=_num(v.get("profit_factor"))
    check("validation_profit_factor",pf is not None and pf>=1 and factor is not None and factor>=pf)
    pnl=_num(v.get("net_pnl_after_recorded_costs"))
    check("positive_validation_net_pnl",pnl is not None and pnl>0)
    # Hard evidence gates cannot be satisfied by current retrospective archives.
    blockers=["untouched_holdout_not_proven","claim_verification_not_established",
              "point_in_time_market_data_not_proven","execution_adapter_not_approved",
              "shared_r_expectancy_drawdown_rank_contract_not_validated"]
    if v.get("market")=="futures":
        blockers.append("funding_coverage_not_proven")
    return {"ruleset":"news_confirmation_promotion_review_v1",
            "development_run_id":development.get("id"),"validation_run_id":validation.get("id"),
            "checks":checks,"failed_checks":reasons,"mandatory_blockers":blockers,
            "status":"blocked","promotion_eligible":False,"execution_authorized":False,
            "thresholds":{"min_test_trades":n,"min_profit_factor":pf},
            "validation_window_is_untouched_holdout":False}
