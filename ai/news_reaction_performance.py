"""Observation metrics, separate from actual paper-trading P&L."""

COUNT_FIELDS = ("evaluations", "directional", "neutral", "unknown_bias", "observed",
                "aligned", "opposed", "flat_directional", "insufficient_data",
                "directional_observed")

def _metrics(row):
    counts = {key: int(row.get(key) or 0) for key in COUNT_FIELDS}
    material = counts["aligned"] + counts["opposed"]
    scored = material + counts["flat_directional"]
    return {**counts,
            "pending": counts["evaluations"] - counts["observed"],
            "material_directional_sample": material,
            "scored_directional_sample": scored,
            "material_alignment_pct": 100 * counts["aligned"] / material if material else None,
            "directional_alignment_pct": 100 * counts["aligned"] / scored if scored else None,
            "observation_coverage_pct": 100 * counts["observed"] / counts["evaluations"] if counts["evaluations"] else None}

def summarize_reaction_groups(rows):
    """Pool counts before dividing; never average pair-level rates."""
    totals = {key: 0 for key in COUNT_FIELDS}
    groups = []
    for row in rows:
        metrics = _metrics(row)
        if not metrics["evaluations"]:
            continue
        for key in COUNT_FIELDS:
            totals[key] += metrics[key]
        groups.append({key: row[key] for key in ("symbol", "market", "timeframe")} | metrics)
    return {"totals": _metrics(totals), "groups": groups}
