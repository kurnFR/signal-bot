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
    assert stored[0][2]["execution_authorized"] is False
    assert beats[-1]["status"] == "ok"
