from ai.news_reaction_performance import summarize_reaction_groups

def row(symbol, **counts):
    return {"symbol": symbol, "market": "spot", "timeframe": "1h", **counts}

def test_pooled_alignment_and_coverage():
    result = summarize_reaction_groups([
        row("BTCUSDT", evaluations=10, directional=8, neutral=2, observed=7,
            aligned=3, opposed=1, flat_directional=2, directional_observed=6),
        row("ETHUSDT", evaluations=2, directional=2, observed=2,
            opposed=1, insufficient_data=1, directional_observed=1),
    ])
    t = result["totals"]
    assert t["evaluations"] == 12
    assert t["pending"] == 3
    assert t["material_alignment_pct"] == 60
    assert t["directional_alignment_pct"] == 300/7
    assert t["observation_coverage_pct"] == 75
    assert len(result["groups"]) == 2

def test_empty_or_missing_data_is_not_zero_accuracy():
    t = summarize_reaction_groups([])["totals"]
    assert t["material_alignment_pct"] is None
    assert t["directional_alignment_pct"] is None
    assert t["observation_coverage_pct"] is None
    t = summarize_reaction_groups([row("BTCUSDT", evaluations=2, directional=2,
                                    observed=1, insufficient_data=1)])["totals"]
    assert t["pending"] == 1
    assert t["directional_alignment_pct"] is None
    assert t["observation_coverage_pct"] == 50
