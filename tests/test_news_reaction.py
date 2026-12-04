from ai.news_reaction import observe_reaction

D = 60_000
EVAL = 1_000
DUE = EVAL + 4 * D + 15_000

def candles(last=104):
    return [{"open_time": (i+1)*D, "close_time": (i+2)*D-1, "is_closed": 1,
             "open": 100, "close": last if i == 2 else 100} for i in range(3)]

def test_reaction_waits_for_full_window():
    assert observe_reaction(candles(), EVAL, DUE-1, "1m", 2, "long")["status"] == "pending"

def test_material_direction_and_alignment():
    assert observe_reaction(candles(), EVAL, DUE, "1m", 2, "long")["status"] == "aligned"
    assert observe_reaction(candles(), EVAL, DUE, "1m", 2, "short")["status"] == "opposed"
    assert observe_reaction(candles(96), EVAL, DUE, "1m", 2, "short")["status"] == "aligned"
    assert observe_reaction(candles(), EVAL, DUE, "1m", 2, "neutral")["status"] == "direction_observed"
    assert observe_reaction(candles(101), EVAL, DUE, "1m", 2, "long")["status"] == "no_material_move"

def test_gaps_partial_candles_and_unknown_atr():
    missing = candles()[1:]
    assert observe_reaction(missing, EVAL, DUE, "1m", 2, "long")["status"] == "insufficient_data"
    rows = candles()
    rows[-1]["is_closed"] = 0
    assert observe_reaction(rows, EVAL, DUE, "1m", 2, "long")["status"] == "insufficient_data"
    assert observe_reaction(candles(), EVAL, DUE, "1m", None, "long")["status"] == "insufficient_data"

def test_overlapping_and_late_candles_do_not_change_result():
    rows = [{"open_time": 0, "close_time": D-1, "is_closed": 1, "open": 100, "close": 1000}]
    rows += candles()
    rows += [{"open_time": 4*D, "close_time": 5*D-1, "is_closed": 1, "open": 100, "close": 1}]
    result = observe_reaction(rows, EVAL, DUE, "1m", 2, "long")
    assert result["status"] == "aligned"
    assert result["return_pct"] > 0
    assert result["last_close_ms"] == 4*D-1
