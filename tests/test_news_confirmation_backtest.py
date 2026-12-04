from datetime import datetime, timezone
from unittest.mock import Mock
import pytest
from ai.news_confirmation_backtest import ResearchSettings, run_research, candidate
from ai.news_evidence_fusion import fuse_evidence, RULESET

D=60000
EVAL=1800000001000
OBS=EVAL+255000
FIRST=((EVAL+D-1)//D)*D
ENTRY=(OBS//D+1)*D
END=ENTRY+10*D

def stamp(ms):
    return datetime.fromtimestamp(ms/1000,timezone.utc)

def watch(id=1, bias="short", market="futures", **overrides):
    ctx={"atr":2,"return_1_candle_pct":-2,"absolute_move_atr":2,"relative_volume_20_median":4}
    reaction={"status":"aligned","direction":"down" if bias=="short" else "up",
              "move_atr":-2 if bias=="short" else 2,"first_open_ms":FIRST,
              "last_close_ms":FIRST+3*D-1,"evaluation_ms":EVAL,"observed_ms":OBS,
              "execution_authorized":False,"observation_only":True,
              "confirmation":{"ruleset":RULESET,"status":"aligned_research_candidate","execution_authorized":False}}
    return {"id":id,"symbol":"BTCUSDT","market":market,"timeframe":"1m","evaluated_at":stamp(EVAL),
            "observed_at":stamp(OBS),"evidence":{"market_context":ctx,"fusion":fuse_evidence([],ctx),"min_confidence":75},
            "model_output":{"bias":bias,"confidence":90},"stored_status":"aligned","reaction":reaction,**overrides}

def bar(t=ENTRY, o=100,h=101,l=91,c=95):
    return {"open_time":t,"close_time":t+D-1,"open":o,"high":h,"low":l,"close":c,"is_closed":1}

def report(rows, bars, cutoff=END, market="futures", settings=None, funding=()):
    fetch=Mock(return_value=bars)
    result=run_research(rows,"BTCUSDT",market,"1m",cutoff,fetch,
                        settings or ResearchSettings(),funding_events=funding)
    return result,fetch

def test_entry_strictly_after_observation_and_costs():
    result,fetch=report([watch()],[bar()])
    trade=result["trades"][0]
    assert trade["entry_ms"]==ENTRY>OBS
    fetch.assert_called_once_with("BTCUSDT","futures","1m",ENTRY,ENTRY+12*D,END)
    assert trade["entry_exec_price"]==pytest.approx(99.95)
    assert trade["stop_price"]==pytest.approx(103.95)
    assert trade["target_price"]==pytest.approx(91.95)
    assert trade["exit_reason"]=="TP"
    assert trade["fees"]>0
    assert trade["net_pnl"]==pytest.approx(trade["gross_pnl"]-trade["fees"])
    assert result["net_pnl_after_recorded_costs"]==pytest.approx(trade["net_pnl"])
    assert result["win_rate_pct"]==100
    assert result["profit_factor"] is None
    assert result["funding_coverage"]=="unknown"
    assert result["execution_authorized"] is False

def test_dual_touch_stop_first_and_overlapping_candidate_skipped():
    result,_=report([watch(),watch(id=2)],[bar(h=105,l=90)])
    assert result["closed_trades"]==1
    assert result["trades"][0]["exit_reason"]=="SL"
    assert result["losses"]==1
    assert result["max_closed_trade_drawdown_pct"]>0
    assert result["profit_factor"]==0
    assert result["dispositions"]["overlap_skipped"]==1

def test_gap_stop_and_recorded_funding():
    bars=[bar(h=101,l=98,c=99),bar(ENTRY+D,o=110,h=111,l=108,c=109)]
    result,_=report([watch()],bars,funding=[(ENTRY+1000,100,0.001)])
    trade=result["trades"][0]
    assert trade["exit_reason"]=="SL"
    assert trade["exit_price_raw"]==110
    assert trade["funding_cost"]<0
    assert trade["funding_event_count"]==1
    assert trade["net_pnl"]==pytest.approx(trade["gross_pnl"]-trade["fees"]-trade["funding_cost"])

def test_missing_candle_halts_and_does_not_fabricate_pnl():
    result,_=report([watch(),watch(id=2)],[bar(ENTRY+D)])
    assert result["halted_on_incomplete_trade"] is True
    assert result["closed_trades"]==0
    assert result["net_pnl_after_recorded_costs"] is None
    assert result["dispositions"]["unprocessed_after_incomplete_trade"]==1

def test_incomplete_cutoff_never_forces_exit():
    result,_=report([watch()],[bar(h=101,l=98,c=99)],cutoff=ENTRY+D-1)
    assert result["dispositions"]["pending_exit"]==1
    assert result["closed_trades"]==0
    result,fetch=report([watch()],[],cutoff=ENTRY-1)
    assert result["dispositions"]["pending_entry"]==1
    fetch.assert_not_called()

def test_timeout_and_unlevered_notional():
    settings=ResearchSettings(stop_atr=.25,max_hold_bars=1,risk_pct=5)
    result,_=report([watch()],[bar(h=100.1,l=99.8,c=99.9)],settings=settings)
    trade=result["trades"][0]
    assert trade["exit_reason"]=="TIMEOUT"
    assert trade["entry_notional"]*(1+settings.fee_rate)<=settings.initial_equity+1e-8

def test_unrecorded_legacy_and_spot_short_excluded():
    for row,reason in [(watch(observed_at=None),"reaction_not_recorded"),
        (watch(stored_status="opposed"),"not_research_candidate"),
        (watch(market="spot"),"spot_short_unsupported")]:
        result,fetch=report([row],[],market=row["market"])
        assert result["dispositions"][reason]==1
        assert result["win_rate_pct"] is None
        fetch.assert_not_called()

def test_invalid_settings_scope_and_funding():
    with pytest.raises(ValueError):
        report([watch()],[],settings=ResearchSettings(risk_pct=True))
    with pytest.raises(ValueError):
        report([watch()],[],funding=[(END+1,100,0.01)])
    with pytest.raises(ValueError):
        report([watch(),watch()],[])
