from datetime import datetime, timezone
from ai import news_reaction_worker as worker

def test_worker_persists_observation_without_trade_authorization(monkeypatch):
    evaluated = 1_800_000_001_000
    now = evaluated + 255_000
    first = ((evaluated + 59_999) // 60_000) * 60_000
    row = {"id": 7, "symbol": "BTCUSDT", "market": "futures", "timeframe": "1m",
           "evaluated_at": datetime.fromtimestamp(evaluated / 1000, timezone.utc),
           "evidence": '{"market_context":{"atr":2}}', "model_output": '{"bias":"short"}'}
    candles = [{"open_time": first+i*60000, "close_time": first+(i+1)*60000-1,
                "open": 100, "close": 95 if i == 2 else 100, "is_closed": 1} for i in range(3)]
    stored, beats = [], []
    monkeypatch.setattr(worker, "REACTION_TIMEFRAMES", ("1m",))
    monkeypatch.setattr(worker, "due_evaluations", lambda tf, cutoff: [row] if cutoff >= evaluated else [])
    monkeypatch.setattr(worker, "reaction_candles", lambda *args: candles)
    monkeypatch.setattr(worker, "store_reaction", lambda *args: stored.append(args))
    monkeypatch.setattr(worker, "heartbeat", lambda *args, **kwargs: beats.append(kwargs))
    assert worker.poll_once(now-1) == 0
    assert worker.poll_once(now) == 1
    assert stored[0][0] == 7
    assert stored[0][2]["status"] == "aligned"
    assert stored[0][2]["observation_only"] is True
    receipt = stored[0][2]["market_read_receipt"]
    assert receipt["status"] == "recorded_read"
    assert receipt["read_completed_ms"] == now
    assert receipt["bars"][-1]["close"] == 95
    assert receipt["source_ingestion_time_known"] is False
    assert stored[0][2]["execution_authorized"] is False
    assert stored[0][2]["confirmation"]["status"] == "not_eligible"
    assert "missing_versioned_fusion" in stored[0][2]["confirmation"]["reasons"]
    assert beats[-1]["status"] == "ok"


def test_worker_preserves_frozen_research_candidate_without_trade_authorization(monkeypatch):
    from ai.news_evidence_fusion import fuse_evidence
    evaluated = 1_800_000_001_000
    now = evaluated + 255_000
    first = ((evaluated + 59_999) // 60_000) * 60_000
    ctx = {"atr":2,"return_1_candle_pct":-2,"absolute_move_atr":2,"relative_volume_20_median":4}
    row = {"id": 8, "symbol": "BTCUSDT", "market": "futures", "timeframe": "1m",
           "evaluated_at": datetime.fromtimestamp(evaluated/1000,timezone.utc),
           "evidence":{"market_context":ctx,"fusion":fuse_evidence([],ctx),"min_confidence":75},
           "model_output":{"bias":"short","confidence":90}}
    candles = [{"open_time":first+i*60000,"close_time":first+(i+1)*60000-1,
                "open":100,"close":95 if i==2 else 100,"is_closed":1} for i in range(3)]
    stored=[]
    monkeypatch.setattr(worker,"REACTION_TIMEFRAMES",("1m",))
    monkeypatch.setattr(worker,"due_evaluations",lambda *args:[row])
    monkeypatch.setattr(worker,"reaction_candles",lambda *args:candles)
    monkeypatch.setattr(worker,"store_reaction",lambda *args:stored.append(args))
    monkeypatch.setattr(worker,"heartbeat",lambda *args,**kwargs:None)
    assert worker.poll_once(now)==1
    confirmation=stored[-1][2]["confirmation"]
    assert confirmation["status"]=="aligned_research_candidate"
    assert confirmation["execution_authorized"] is False
    assert worker.poll_once(now+120001)==1
    assert stored[-1][2]["confirmation"]["status"]=="not_eligible"
