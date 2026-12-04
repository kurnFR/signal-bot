import pytest
from ai.news_futures_evidence import summarize_open_interest

NOW = 100_000_000
HOUR = 3_600_000

def row(stamp, value):
    return {"event_time": stamp, "open_interest": value}

def test_oi_change_uses_base_units_and_point_in_time():
    result = summarize_open_interest([row(NOW-HOUR, 100), row(NOW, 90), row(NOW+1, 1)], NOW)
    assert result["oi_contracts"] == 90
    assert result["oi_change_1h_pct"] == pytest.approx(-10)
    assert result["oi_baseline_event_ms"] == NOW-HOUR

def test_oi_stale_or_future_is_unknown():
    assert summarize_open_interest([row(NOW-300001, 100)], NOW)["oi_contracts"] is None
    assert summarize_open_interest([row(NOW+1, 100)], NOW)["oi_contracts"] is None
    assert summarize_open_interest([], NOW)["oi_contracts"] is None

def test_oi_baseline_missing_or_too_recent():
    result = summarize_open_interest([row(NOW-HOUR+1, 100), row(NOW, 90)], NOW)
    assert result["oi_contracts"] == 90
    assert result["oi_change_1h_pct"] is None

def test_oi_invalid_and_conflicting_samples():
    assert summarize_open_interest([row(NOW, float("inf"))], NOW)["oi_contracts"] is None
    assert summarize_open_interest([row(NOW, 0)], NOW)["oi_contracts"] is None
    assert summarize_open_interest([row(NOW, 100), row(NOW, 200)], NOW)["oi_contracts"] is None

def test_oi_boundary():
    latest = NOW-300000
    baseline = latest-HOUR-300000
    result = summarize_open_interest([row(latest, 110), row(baseline, 100)], NOW)
    assert result["oi_change_1h_pct"] == pytest.approx(10)
