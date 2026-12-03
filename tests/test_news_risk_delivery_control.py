from unittest.mock import MagicMock
import pytest
from db.news_risk_delivery import risk_delivery_enabled

def connection(row):
    conn = MagicMock()
    conn.cursor.return_value.__enter__.return_value.fetchone.return_value = row
    return conn

@pytest.mark.parametrize("row,expected", [(None,False),((None,),False),((0,),False),((1,),True),((2,),False),(("1",),False),((True,),False)])
def test_risk_opt_in_requires_exact_saved_value(monkeypatch,row,expected):
    monkeypatch.setenv("NEWS_RISK_TELEGRAM_ENABLED","1")
    conn = connection(row)
    assert risk_delivery_enabled(conn) is expected
    conn.close.assert_not_called()

def test_ceiling_closed_never_queries(monkeypatch):
    monkeypatch.delenv("NEWS_RISK_TELEGRAM_ENABLED",raising=False)
    conn = connection((1,))
    assert risk_delivery_enabled(conn) is False
    conn.cursor.assert_not_called()

def test_database_failure_fails_closed(monkeypatch):
    monkeypatch.setenv("NEWS_RISK_TELEGRAM_ENABLED","1")
    conn = connection((1,))
    conn.cursor.side_effect = RuntimeError("unavailable")
    assert risk_delivery_enabled(conn) is False
    conn.close.assert_not_called()

@pytest.mark.parametrize("value", [-1,2,True,"1",1.0])
def test_invalid_risk_setting(value):
    from db.news_ai_control import validate_settings
    with pytest.raises(ValueError):
        validate_settings(risk_telegram_enabled=value)
