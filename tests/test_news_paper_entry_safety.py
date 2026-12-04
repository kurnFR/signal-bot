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


def setup_fill(monkeypatch, *, telegram=False, active=True):
    from datetime import timedelta
    now = int(datetime.now(timezone.utc).timestamp() * 1000)
    opened = (now // 60000) * 60000
    monkeypatch.setattr(execution.time,"time",lambda:(opened+1000)/1000)
    monkeypatch.setattr(execution,"claim_news_signal",Mock(return_value=True))
    s = signal(created_at=datetime.fromtimestamp((opened-1000)/1000,timezone.utc))
    e = {"category":"macro_calendar","scheduled_at":datetime.now(timezone.utc)-timedelta(minutes=2),"actual_value":"1.0"}
    monkeypatch.setattr(execution,"get_news_event",Mock(return_value=e))
    cfg = {"id":99,"symbol":"BTCUSDT","market":"futures","timeframe":"1m","strategy_name":"news_ai_overlay",
           "allocated_capital":1234,"risk_per_trade_pct":0.5,"telegram_enabled":telegram}
    monkeypatch.setattr(execution,"get_active_news_paper_config",Mock(side_effect=[cfg,cfg if active else None]))
    monkeypatch.setattr(execution,"_has_open_technical_position",Mock(return_value=False))
    monkeypatch.setattr(execution,"count_news_trades_opened_today",Mock(return_value=0))
    monkeypatch.setattr(execution,"get_effective_settings",lambda:{"min_confidence":75,"max_trades_per_day":3})
    monkeypatch.setattr(execution,"check_circuit_breakers",Mock(return_value=(True,"ok")))
    monkeypatch.setattr(execution,"_compute_trade",Mock(return_value=proposed()))
    trade = {**proposed(),"candle_open_time":opened}
    monkeypatch.setattr(execution,"_next_open_trade",Mock(return_value=trade))
    lock = MagicMock()
    lock.__enter__.return_value.is_owned.return_value = True
    monkeypatch.setattr(execution,"PaperEngineAdvisoryLock",Mock(return_value=lock))
    conn = MagicMock()
    cur = conn.cursor.return_value.__enter__.return_value
    cur.fetchone.side_effect = [{"acted_on":0,"processing_at":datetime.now(timezone.utc)},None]
    cur.rowcount = 1
    monkeypatch.setattr(execution,"get_pool",Mock(return_value=MagicMock(get_connection=Mock(return_value=conn))))
    insert = Mock(return_value=42)
    monkeypatch.setattr(execution,"insert_paper_position",insert)
    mark = Mock()
    monkeypatch.setattr(execution,"mark_news_signal_acted",mark)
    alert = Mock()
    monkeypatch.setattr(execution,"send_news_signal_alert",alert)
    return s, cfg, conn, cur, insert, mark, alert

@pytest.mark.parametrize("telegram",[False,True])
def test_fill_and_disposition_share_transaction_and_use_config(monkeypatch,telegram):
    s,cfg,conn,cur,insert,mark,alert = setup_fill(monkeypatch,telegram=telegram)
    assert execution.process_signal(s) is True
    assert insert.call_args.args[0] == cfg
    assert insert.call_args.kwargs["connection"] is conn
    assert cur.execute.call_args.args[1] == (42,None,7)
    conn.commit.assert_called_once()
    conn.rollback.assert_not_called()
    mark.assert_not_called()
    assert alert.call_count == int(telegram)

def test_paused_config_at_fill_prevents_position(monkeypatch):
    s,cfg,conn,cur,insert,mark,alert = setup_fill(monkeypatch,active=False)
    assert execution.process_signal(s) is False
    insert.assert_not_called()
    alert.assert_not_called()
    conn.commit.assert_not_called()
    mark.assert_called_once_with(7,skip_reason="inactive_news_overlay_config")

def test_failed_disposition_rolls_back_position(monkeypatch):
    s,cfg,conn,cur,insert,mark,alert = setup_fill(monkeypatch)
    cur.rowcount = 0
    assert execution.process_signal(s) is False
    insert.assert_called_once()
    conn.rollback.assert_called_once()
    conn.commit.assert_not_called()
    alert.assert_not_called()


def test_exact_overlay_config_roundtrip_in_isolated_mariadb():
    import uuid
    from db.db import get_pool, get_active_news_paper_config
    try:
        conn = get_pool().get_connection()
    except Exception:
        pytest.skip("MariaDB unavailable")
    symbol = "ZZNEWS" + uuid.uuid4().hex[:10].upper()
    isolated = False
    try:
        with conn.cursor() as cur:
            cur.execute("SELECT DATABASE()")
            isolated = cur.fetchone()[0] == "signal_bot_test"
            if not isolated:
                pytest.skip("Requires isolated signal_bot_test")
            cur.execute("""INSERT INTO paper_configs
                (symbol,market,timeframe,strategy_name,is_active,allocated_capital,risk_per_trade_pct,telegram_enabled)
                VALUES (%s,'futures','1h','news_ai_overlay',0,1234,0.5,0)""",(symbol,))
            config_id = cur.lastrowid
            conn.commit()
            assert get_active_news_paper_config(symbol,"futures","1h") is None
            cur.execute("UPDATE paper_configs SET is_active=1 WHERE id=%s",(config_id,))
            conn.commit()
            config = get_active_news_paper_config(symbol,"futures","1h")
            assert config["id"] == config_id
            assert float(config["allocated_capital"]) == 1234
            assert not config["telegram_enabled"]
            assert get_active_news_paper_config(symbol,"spot","1h") is None
            locked = get_active_news_paper_config(symbol,"futures","1h",connection=conn)
            assert locked["id"] == config_id
            conn.rollback()
            cur.execute("UPDATE paper_configs SET archived_at=UTC_TIMESTAMP() WHERE id=%s",(config_id,))
            conn.commit()
            assert get_active_news_paper_config(symbol,"futures","1h") is None
    finally:
        conn.rollback()
        if isolated:
            with conn.cursor() as cur:
                cur.execute("DELETE FROM paper_configs WHERE symbol=%s AND strategy_name='news_ai_overlay'",(symbol,))
                conn.commit()
        conn.close()
