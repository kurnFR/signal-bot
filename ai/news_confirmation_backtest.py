"""Read-only, single-stream news confirmation research backtest.

Uses stored observations (not retrospectively manufactured confirmations).
Historical OHLCV availability at the time is unproven. Results are simulated,
not paper trades, and never authorize execution.
"""
from collections import Counter
from dataclasses import dataclass, asdict
from datetime import datetime, timezone
import math

from ai.news_reaction import duration_ms
from ai.news_risk_replay import as_object
from ai.news_evidence_fusion import assess_reaction, RULESET
from backtest.accounting import (apply_entry_slippage, calculate_position_size,
    resolve_stop_target_exit, calculate_trade_accounting, calculate_funding_cost)

from ai.news_strategy_identity import RESEARCH_NAME as STRATEGY_NAME
TIMEFRAMES = ("1m","5m","15m","1h","4h","1d")

@dataclass(frozen=True)
class ResearchSettings:
    initial_equity: float = 5000.0
    risk_pct: float = 1.0
    stop_atr: float = 2.0
    target_r: float = 2.0
    max_hold_bars: int = 12
    fee_rate: float = 0.001
    slippage_rate: float = 0.0005

    def validate(self):
        for name, low, high in (("initial_equity",1,1e9),("risk_pct",0.01,5),
                ("stop_atr",0.25,10),("target_r",0.25,10),
                ("fee_rate",0,0.1),("slippage_rate",0,0.1)):
            value=getattr(self,name)
            if type(value) not in (int,float) or not math.isfinite(value) or not low<=value<=high:
                raise ValueError("Invalid "+name)
        if type(self.max_hold_bars) is not int or not 1<=self.max_hold_bars<=100:
            raise ValueError("Invalid max_hold_bars")

def _ms(value):
    if not isinstance(value,datetime):
        raise ValueError("Missing observation timestamp")
    if value.tzinfo is None:
        value=value.replace(tzinfo=timezone.utc)
    return math.ceil(value.timestamp()*1000)

def candidate(row, cutoff_ms):
    """Recheck persisted confirmation against its frozen inputs and DB time."""
    if row.get("observed_at") is None:
        return "reaction_not_recorded",None
    try:
        evaluated,observed=_ms(row["evaluated_at"]),_ms(row["observed_at"])
        if not evaluated<=observed<=cutoff_ms:
            return "invalid_observation_time",None
        evidence,model,reaction=map(as_object,(row["evidence"],row["model_output"],row["reaction"]))
        confirmation=as_object(reaction.get("confirmation"))
        if (row.get("stored_status")!="aligned" or confirmation.get("ruleset")!=RULESET
                or confirmation.get("status")!="aligned_research_candidate"
                or confirmation.get("execution_authorized") is not False
                or reaction.get("execution_authorized") is not False
                or reaction.get("observation_only") is not True):
            return "not_research_candidate",None
        if reaction.get("evaluation_ms")!=evaluated or reaction.get("observed_ms")!=observed:
            return "observation_timestamp_mismatch",None
        status=assess_reaction(evidence.get("fusion"),model,reaction,evidence.get("min_confidence"),
                               evaluated,observed,row["timeframe"])
        if status["status"]!="aligned_research_candidate":
            return "confirmation_recheck_failed",None
        if row["timeframe"] not in TIMEFRAMES:
            return "unsupported_timeframe",None
        if row["market"]=="spot" and model["bias"]=="short":
            return "spot_short_unsupported",None
        raw_atr=as_object(evidence.get("market_context")).get("atr")
        if type(raw_atr) not in (int,float):
            return "invalid_atr",None
        atr=float(raw_atr)
        if not math.isfinite(atr) or atr<=0:
            return "invalid_atr",None
        interval=duration_ms(row["timeframe"])
        # Entry strictly after the recorded observation, not reaction candle close.
        entry=(observed//interval+1)*interval
        return "candidate",{"evaluation_id":row["id"],"entry_ms":entry,"observed_ms":observed,
            "direction":model["bias"].upper(),"atr":atr}
    except (ValueError,TypeError,KeyError,OverflowError):
        return "invalid_frozen_evidence",None

def _bar(row, expected, duration, cutoff):
    if (type(row["open_time"]) is not int or row["open_time"]!=expected
            or type(row["close_time"]) is not int
            or row["close_time"] not in (expected+duration-1,expected+duration)
            or row["close_time"]>cutoff or row.get("is_closed")!=1):
        raise ValueError("Missing or invalid closed candle")
    opening,high,low,close=(float(row[k]) for k in ("open","high","low","close"))
    if not all(math.isfinite(v) and v>0 for v in (opening,high,low,close)):
        raise ValueError("Invalid OHLC")
    if low>min(opening,close) or high<max(opening,close):
        raise ValueError("Invalid OHLC range")
    return opening,high,low,close

def simulate_candidate(c, equity, settings, duration, cutoff_ms, candles, market, funding_events):
    start=c["entry_ms"]
    if start+duration-1>cutoff_ms:
        return "pending_entry",None
    if not candles:
        return "missing_candles",None
    direction=c["direction"]
    try:
        raw_entry=_bar(candles[0],start,duration,cutoff_ms)[0]
        fill=apply_entry_slippage(raw_entry,direction,settings.slippage_rate)
        distance=c["atr"]*settings.stop_atr
        sign=1 if direction=="LONG" else -1
        stop,target=fill-sign*distance,fill+sign*distance*settings.target_r
        if not all(math.isfinite(v) and v>0 for v in (stop,target,distance)):
            return "invalid_order_levels",None
        size=calculate_position_size(equity,settings.risk_pct,fill,stop)
        # No leveraged exposure in this initial research contract. Reserve entry fee.
        quantity=min(size.quantity,equity/(fill*(1+settings.fee_rate)))
        if quantity<=0:
            return "capital_exhausted",None
        for i in range(settings.max_hold_bars):
            expected=start+i*duration
            if expected+duration-1>cutoff_ms:
                return "pending_exit",None
            if i>=len(candles):
                return "missing_candles",None
            bar=candles[i]
            opening,high,low,close=_bar(bar,expected,duration,cutoff_ms)
            resolved=resolve_stop_target_exit(direction,opening,high,low,stop,target)
            if resolved:
                raw_exit,reason=resolved
                # On entry bar the position is opened at the raw open; a
                # slippage-induced immediate crossing still fills at that open.
                exit_ms=expected if raw_exit==opening else bar["close_time"]
            elif i==settings.max_hold_bars-1:
                raw_exit,reason,exit_ms=close,"TIMEOUT",bar["close_time"]
            else:
                continue
            if market=="futures":
                funding_end=exit_ms-1 if resolved and raw_exit==opening else exit_ms
                events=[(mp,rate) for stamp,mp,rate in funding_events if start<stamp<=funding_end]
                cost=calculate_funding_cost(quantity,events) if events else 0.0
                cost=cost if direction=="LONG" else -cost
                funding_status="recorded_events_only_coverage_unknown"
            else:
                events=[]
                cost=0.0
                funding_status="not_applicable"
            pnl=calculate_trade_accounting(direction,quantity,raw_entry,raw_exit,settings.fee_rate,
                entry_slippage_pct=settings.slippage_rate,stop_price=stop,funding_cost=cost)
            return "closed",{**c,**pnl,"entry_price_raw":raw_entry,"exit_price_raw":raw_exit,
                "exit_ms":exit_ms,"exit_bar_open_ms":expected,"exit_reason":reason,
                "stop_price":stop,"target_price":target,"quantity":quantity,
                "entry_notional":fill*quantity,"funding_status":funding_status,
                "funding_event_count":len(events),"holding_bars":i+1}
    except (KeyError,ValueError,TypeError,OverflowError):
        return "invalid_candle_or_accounting",None
    return "missing_candles",None

def run_research(rows, symbol, market, timeframe, cutoff_ms, fetch_candles, settings, limit=500,
                 funding_events=()):
    settings.validate()
    if (market not in ("spot","futures") or timeframe not in TIMEFRAMES
            or type(limit) is not int or not 1<=limit<=500 or type(cutoff_ms) is not int):
        raise ValueError("Invalid research scope")
    events=list(funding_events)
    if market=="spot" and events:
        raise ValueError("Spot funding is not applicable")
    previous=-1
    for stamp,mp,rate in events:
        if (type(stamp) is not int or not previous<stamp<=cutoff_ms
                or not math.isfinite(mp) or mp<=0 or not math.isfinite(rate)):
            raise ValueError("Invalid funding series")
        previous=stamp
    counts=Counter()
    candidates=[]
    seen=set()
    for row in rows[:limit]:
        if (row["symbol"],row["market"],row["timeframe"])!=(symbol,market,timeframe):
            raise ValueError("Mixed research scope")
        if row["id"] in seen:
            raise ValueError("Duplicate evaluation ID")
        seen.add(row["id"])
        state,c=candidate(row,cutoff_ms)
        counts[state]+=1
        if c:
            candidates.append(c)
    evaluation_counts=counts.copy()
    duration=duration_ms(timeframe)
    equity=peak=settings.initial_equity
    drawdown=0.0
    trades=[]
    blocked_until=-1
    halted=False
    for c in sorted(candidates,key=lambda c:(c["entry_ms"],c["observed_ms"],c["evaluation_id"])):
        if halted:
            counts["unprocessed_after_incomplete_trade"]+=1
            continue
        if c["entry_ms"]<=blocked_until:
            counts["overlap_skipped"]+=1
            continue
        if equity<=0:
            counts["capital_exhausted"]+=1
            continue
        start=c["entry_ms"]
        candles=fetch_candles(symbol,market,timeframe,start,start+settings.max_hold_bars*duration,cutoff_ms) if start+duration-1<=cutoff_ms else []
        state,trade=simulate_candidate(c,equity,settings,duration,cutoff_ms,candles,market,events)
        counts[state]+=1
        if not trade:
            # Missing data can hide an open trade and its P&L; do not
            # fabricate a flat account and continue compounding.
            if state in ("missing_candles","invalid_candle_or_accounting","pending_entry","pending_exit"):
                halted=True
            continue
        equity+=trade["net_pnl"]
        peak=max(peak,equity)
        drawdown=max(drawdown,(peak-equity)/peak*100)
        trade["equity_after"]=equity
        trades.append(trade)
        blocked_until=trade["exit_bar_open_ms"]
    wins=sum(t["net_pnl"]>0 for t in trades)
    losses=sum(t["net_pnl"]<0 for t in trades)
    profit=sum(t["net_pnl"] for t in trades if t["net_pnl"]>0)
    loss=-sum(t["net_pnl"] for t in trades if t["net_pnl"]<0)
    return {"scope":"single_stream_confirmation_research","strategy_name":STRATEGY_NAME,
        "promotion_eligible":False,"symbol":symbol,"market":market,
        "timeframe":timeframe,"cutoff_ms":cutoff_ms,"settings":asdict(settings),
        "execution_authorized":False,"claim_verified":False,
        "point_in_time_candle_availability_proven":False,
        "funding_coverage":"unknown" if market=="futures" else "not_applicable",
        "evaluation_limit":limit,"truncated":len(rows)>limit,"halted_on_incomplete_trade":halted,
        "sample_complete":not halted and len(rows)<=limit,
        "evaluations":len(seen),"evaluation_ids":sorted(seen),"research_candidates":len(candidates),
        "candidate_ids":[c["evaluation_id"] for c in sorted(candidates,key=lambda c:(c["entry_ms"],c["observed_ms"],c["evaluation_id"]))],
        "evaluation_dispositions":{k:v for k,v in evaluation_counts.items()},
        "trade_dispositions":{k:v for k,v in counts.items() if k not in evaluation_counts},
        "dispositions":dict(counts),"closed_trades":len(trades),
        "wins":wins,"losses":losses,"breakeven":len(trades)-wins-losses,
        "win_rate_pct":100*wins/len(trades) if trades else None,
        "profit_factor":profit/loss if loss else None,
        "net_pnl_after_recorded_costs":equity-settings.initial_equity if trades else None,
        "total_fees":sum(t["fees"] for t in trades) if trades else None,
        "recorded_funding_cost":sum(t["funding_cost"] for t in trades) if trades else None,
        "ending_closed_trade_equity":equity,
        "max_closed_trade_drawdown_pct":drawdown if trades else None,"trades":trades}
