from datetime import datetime, timezone
from unittest.mock import MagicMock, Mock
import pytest
from ai import news_execution as execution

OPEN = 1_800_000_000_000

def signal(**overrides):
    return {"id": 7, "news_event_id": 3, "symbol": "BTCUSDT", "market": "futures",
            "timeframe": "1m", "bias": "long", "confidence": 90, "trade_timing": "trade_immediately",
            "time_horizon": "scalp", "created_at": datetime.fromtimestamp((OPEN-1000)/1000, timezone.utc), **overrides}

def event(**overrides):
    return {"category":"macro_calendar", "scheduled_at":datetime.fromtimestamp((OPEN-60000)/1000,timezone.utc),
            "actual_value":"1.0", **overrides}

def proposed():
    return {"direction":"LONG","entry_price":99,"stop_loss":95,"take_profit":110,
            "atr_at_signal":2,"current_close":99,"candle_open_time":OPEN-60000}

def test_next_open_uses_current_candle_and_rebases_stop_target(monkeypatch):
    monkeypatch.setattr(execution.time,"time",lambda:(OPEN+1000)/1000)
    monkeypatch.setattr(execution,"fetch_latest_open_candle",lambda *a:{"open_time":OPEN,"open":100,"close":101})
    monkeypatch.setattr(execution,"get_effective_settings",lambda:{"stop_atr_mult":2,"tp_r_scalp":3})
    trade = execution._next_open_trade(signal(),event(),proposed())
    assert trade["candle_open_time"] == OPEN
    assert trade["current_close"] == 101
    assert trade["entry_price"] == execution.apply_entry_slippage(100,"LONG",execution.BACKTEST_SLIPPAGE_PCT)
    assert trade["stop_loss"] == pytest.approx(trade["entry_price"]-4)
    assert trade["take_profit"] == pytest.approx(trade["entry_price"]+12)

@pytest.mark.parametrize("opened,now,created",[
    (OPEN-60000,OPEN,OPEN-1000),
    (OPEN,OPEN+60000,OPEN-1000),
    (OPEN,OPEN-1,OPEN-1000),
    (OPEN,OPEN+1000,OPEN+1),
    (OPEN+60000,OPEN+60001,OPEN-1000),
])
def test_reject_stale_future_or_predecision_fills(monkeypatch,opened,now,created):
    monkeypatch.setattr(execution.time,"time",lambda:now/1000)
    monkeypatch.setattr(execution,"fetch_latest_open_candle",lambda *a:{"open_time":opened,"open":100,"close":100})
    assert execution._next_open_trade(signal(created_at=datetime.fromtimestamp(created/1000,timezone.utc)),event(),proposed()) is None

def test_no_active_config_never_creates_position(monkeypatch):
    from datetime import timedelta
    monkeypatch.setattr(execution,"claim_news_signal",Mock(return_value=True))
    monkeypatch.setattr(execution,"get_news_event",Mock(return_value={"category":"macro_calendar",
        "scheduled_at":datetime.now(timezone.utc)-timedelta(minutes=1),"actual_value":"1.0"}))
    monkeypatch.setattr(execution,"get_active_news_paper_config",Mock(return_value=None))
    mark = Mock()
    insert = Mock()
    monkeypatch.setattr(execution,"mark_news_signal_acted",mark)
    monkeypatch.setattr(execution,"insert_paper_position",insert)
    assert execution.process_signal(signal()) is False
    mark.assert_called_once_with(7,skip_reason="inactive_news_overlay_config")
    insert.assert_not_called()

def test_crypto_news_cannot_use_paper_path(monkeypatch):
    monkeypatch.setattr(execution,"claim_news_signal",Mock(return_value=True))
    monkeypatch.setattr(execution,"get_news_event",Mock(return_value={"category":"crypto_news",
        "published_at":datetime.now(timezone.utc),"headline":"ordinary report"}))
    mark = Mock()
    insert = Mock()
    monkeypatch.setattr(execution,"mark_news_signal_acted",mark)
    monkeypatch.setattr(execution,"insert_paper_position",insert)
    assert execution.process_signal(signal()) is False
    mark.assert_called_once_with(7,skip_reason="news_evidence_unverified")
    insert.assert_not_called()


def test_first_post_decision_window_and_no_later_replay():
    s = signal()
    assert execution._entry_window(s,event(),OPEN-1) == ("pending",OPEN)
    assert execution._entry_window(s,event(),OPEN+1000) == ("ready",OPEN)
    assert execution._entry_window(s,event(),OPEN+60000) == ("expired",OPEN)
    assert execution._entry_window(signal(created_at=datetime.fromtimestamp(OPEN/1000,timezone.utc)),event(),OPEN) == ("pending",OPEN+60000)

def test_prerelease_and_missing_decisions_never_create_entry_windows():
    assert execution._entry_window(signal(created_at=None),event(),OPEN) == ("invalid",None)
    assert execution._entry_window(signal(),event(scheduled_at=datetime.fromtimestamp(OPEN/1000,timezone.utc)),OPEN) == ("invalid",None)
