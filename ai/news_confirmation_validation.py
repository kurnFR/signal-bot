"""Pre-registered confirmation validation, never an authorization contract."""
from dataclasses import asdict
from datetime import datetime, timedelta, timezone
import hashlib
import json
import math
from pathlib import Path
import re

from ai.news_confirmation_backtest import ResearchSettings, TIMEFRAMES
from ai.news_strategy_identity import RESEARCH_NAME
from ai.news_risk import utc_timestamp

RULESET="news_prospective_validation_v1"
# Detect changes to this subset of the research implementation. This is
# not an environment, dependency, model or collector reproducibility hash.
FILES=("ai/news_confirmation_validation.py","ai/news_confirmation_backtest.py",
       "ai/backtest_news_confirmation.py","ai/news_evidence_fusion.py",
       "ai/news_reaction.py","ai/news_risk_replay.py","backtest/accounting.py",
       "ai/news_market_provenance.py","ai/news_strategy_engine.py","ai/news_reaction_worker.py")

def engine_fingerprint():
    root=Path(__file__).resolve().parents[1]
    h=hashlib.sha256()
    for name in FILES:
        h.update(name.encode()+b"\0"+hashlib.sha256((root/name).read_bytes()).digest())
    return h.hexdigest()

def canonical(value):
    raw=json.dumps(value,sort_keys=True,separators=(",",":"),allow_nan=False)
    if len(raw.encode("utf-8"))>512*1024:
        raise ValueError("Validation payload exceeds size limit")
    return raw,hashlib.sha256(raw.encode("utf-8")).hexdigest()

def iso(stamp):
    return stamp.astimezone(timezone.utc).isoformat() if stamp.tzinfo else stamp.replace(tzinfo=timezone.utc).isoformat()

def build_protocol(development, policy, registered, days, fingerprint):
    if type(days) is not int or not 7<=days<=30:
        raise ValueError("Validation days must be 7–30")
    if not isinstance(registered,datetime) or registered.tzinfo is None:
        raise ValueError("Require trusted UTC registration time")
    registered=registered.astimezone(timezone.utc)
    start=(registered+timedelta(days=1)).replace(hour=0,minute=0,second=0,microsecond=0)
    end=start+timedelta(days=days)
    report=development["report"]
    dev_end=utc_timestamp(report.get("end_at"))
    dev_saved=utc_timestamp(development.get("saved_at"))
    if (report.get("strategy_name")!=RESEARCH_NAME or report.get("promotion_eligible") is not False
            or report.get("execution_authorized") is not False or report.get("sample_complete") is not True
            or report.get("truncated") is not False or report.get("halted_on_incomplete_trade") is not False
            or type(report.get("closed_trades")) is not int or report["closed_trades"]<=0
            or dev_end is None or dev_saved is None or not dev_end<=dev_saved<=registered):
        raise ValueError("Require an already saved complete development report with closed trades")
    symbol,market,timeframe=report.get("symbol"),report.get("market"),report.get("timeframe")
    if (not isinstance(symbol,str) or not re.fullmatch(r"[A-Z0-9]{1,20}",symbol)
            or market not in ("spot","futures") or timeframe not in TIMEFRAMES):
        raise ValueError("Invalid development scope")
    settings=ResearchSettings(**report["settings"])
    settings.validate()
    if asdict(settings)!=report["settings"]:
        raise ValueError("Require complete explicit development settings")
    n,pf=policy.get("min_test_trades"),policy.get("min_profit_factor")
    if type(n) is not int or not 30<=n<=100 or type(pf) not in (int,float) or not math.isfinite(pf) or not 1<=pf<=10:
        raise ValueError("Existing promotion thresholds exceed bounded validation support")
    if not re.fullmatch(r"[a-f0-9]{64}",fingerprint):
        raise ValueError("Invalid research engine fingerprint")
    return {"ruleset":RULESET,"strategy_name":RESEARCH_NAME,"development_run_id":development["id"],
            "development_report_sha256":development["report_sha256"],"registered_at":iso(registered),
            "start_at":iso(start),"end_at":iso(end),"days":days,"evaluation_limit":100,
            "symbol":symbol,"market":market,"timeframe":timeframe,"settings":asdict(settings),
            "thresholds":{"min_test_trades":n,"min_profit_factor":pf},
            "engine_sha256":fingerprint,"promotion_eligible":False,"execution_authorized":False}

def evaluate_protocol(protocol, now, fingerprint, run_backtest):
    start,end=utc_timestamp(protocol.get("start_at")),utc_timestamp(protocol.get("end_at"))
    registered=utc_timestamp(protocol.get("registered_at"))
    if (protocol.get("ruleset")!=RULESET or not start or not end or not registered
            or not registered<start<end or end-start!=timedelta(days=protocol["days"])):
        raise ValueError("Invalid locked validation window")
    if now<end:
        raise ValueError("Validation window has not ended")
    if protocol["engine_sha256"]!=fingerprint:
        raise ValueError("Research engine changed since registration")
    settings=ResearchSettings(**protocol["settings"])
    settings.validate()
    report=run_backtest(protocol["symbol"],protocol["market"],protocol["timeframe"],
                        end,protocol["days"],protocol["evaluation_limit"],settings)
    if (report.get("strategy_name")!=RESEARCH_NAME or report.get("promotion_eligible") is not False
            or report.get("execution_authorized") is not False
            or any(report.get(k)!=protocol[k] for k in ("symbol","market","timeframe","settings","evaluation_limit"))
            or utc_timestamp(report.get("start_at"))!=start or utc_timestamp(report.get("end_at"))!=end):
        raise ValueError("Final report does not match locked protocol")
    n,pf=protocol["thresholds"]["min_test_trades"],protocol["thresholds"]["min_profit_factor"]
    def finite(v):
        return type(v) in (int,float) and math.isfinite(v)
    checks={"sample_complete":report.get("sample_complete") is True and report.get("truncated") is False
                           and report.get("halted_on_incomplete_trade") is False,
            "minimum_trades":type(report.get("closed_trades")) is int and report["closed_trades"]>=n,
            "minimum_profit_factor":finite(report.get("profit_factor")) and report["profit_factor"]>=pf,
            "positive_net_pnl":finite(report.get("net_pnl_after_recorded_costs")) and report["net_pnl_after_recorded_costs"]>0}
    return {"ruleset":RULESET,"protocol_sha256":canonical(protocol)[1],"report":report,"checks":checks,
            "status":"diagnostic_pass" if all(checks.values()) else "diagnostic_fail",
            "prospective_parameters_locked":True,"untouched_holdout_proven":False,
            "point_in_time_market_data_proven":False,"promotion_eligible":False,"execution_authorized":False}
