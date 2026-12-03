from datetime import datetime, timezone
from unittest.mock import Mock
import pytest
from ai.news_risk_replay import summarize_replay, replay_watch

EVAL = 1_800_000_001_000
D = 60_000
CUTOFF = EVAL + 255_000

def watch(**overrides):
    return {"id": 7, "symbol": "BTCUSDT", "market": "futures", "timeframe": "1m",
            "evaluated_at": datetime.fromtimestamp(EVAL/1000, timezone.utc),
            "evidence": {"market_context": {"atr": 2}},
            "model_output": {"bias": "short"}, "stored_status": None, **overrides}

def candles():
    first = ((EVAL + D-1)//D)*D
    return [{"open_time": first+i*D, "close_time": first+(i+1)*D-1,
             "open": 100, "close": 95 if i==2 else 100, "is_closed": 1} for i in range(3)]

def test_frozen_prediction_replayed_without_execution():
    fetch = Mock(return_value=candles())
    report = summarize_replay([watch(stored_status="aligned")], CUTOFF, fetch, 10)
    assert report["statuses"] == {"aligned":1}
    assert report["comparisons"] == {"same_status":1}
    assert report["directional_alignment_pct"] == 100
    assert report["execution_authorized"] is False
    assert report["point_in_time_candle_availability_proven"] is False
    fetch.assert_called_once_with("BTCUSDT","futures","1m",EVAL,EVAL+4*D,CUTOFF)

def test_pending_does_not_query_future_candles():
    fetch = Mock()
    report = summarize_replay([watch()], CUTOFF-1, fetch, 10)
    assert report["statuses"] == {"pending":1}
    assert report["directional_alignment_pct"] is None
    fetch.assert_not_called()

def test_future_evaluation_is_rejected():
    with pytest.raises(ValueError):
        replay_watch(watch(), EVAL-1, Mock())

def test_missing_data_and_bounded_sample():
    report = summarize_replay([watch(stored_status="aligned"),watch(id=8)], CUTOFF, Mock(return_value=[]), 1)
    assert report["count"] == 1 and report["truncated"] is True
    assert report["statuses"] == {"insufficient_data":1}
    assert report["comparisons"] == {"different_status":1}
    assert report["directional_alignment_pct"] is None
    assert summarize_replay([], CUTOFF, Mock(), 10)["directional_alignment_pct"] is None


def test_off_grid_candles_cannot_establish_alignment():
    rows = [{**r, "open_time": r["open_time"]-1, "close_time": r["close_time"]-1} for r in candles()]
    report = summarize_replay([watch()], CUTOFF, Mock(return_value=rows), 10)
    assert report["statuses"] == {"insufficient_data": 1}
    assert report["directional_alignment_pct"] is None

@pytest.mark.parametrize("timeframe", [42, [], "999999999999999999999m"])
def test_malformed_timeframe_is_insufficient(timeframe):
    fetch = Mock()
    report = summarize_replay([watch(timeframe=timeframe)], CUTOFF, fetch, 10)
    assert report["statuses"] == {"insufficient_data": 1}
    fetch.assert_not_called()
