"""Human-readable risk digest; never a trade signal."""
from html import escape
import math

def _number(value, suffix="", precision=3):
    try:
        if value is None or isinstance(value, bool):
            return "Unknown"
        number = float(value)
        return f"{number:.{precision}f}{suffix}" if math.isfinite(number) else "Unknown"
    except (TypeError, ValueError, OverflowError):
        return "Unknown"

def risk_candidate(row):
    evidence = row.get("evidence") or {}
    ctx = evidence.get("market_context") or {}
    return bool(ctx.get("price_shock_candidate") is True or
                ctx.get("volume_shock_candidate") is True or
                any(s.get("risk_candidates") for s in evidence.get("sources", [])))

def format_risk_digest(rows):
    """At most three distinct pairs; bounded, HTML-safe and explicitly observational."""
    lines = ["<b>MARKET RISK WATCH</b>", "Observation only — not an entry signal.",
             "News claims are not independently verified.", ""]
    seen = set()
    for row in rows:
        if row["symbol"] in seen or not risk_candidate(row):
            continue
        seen.add(row["symbol"])
        ctx = row["evidence"].get("market_context") or {}
        model = row.get("model_output") or {}
        fusion = row["evidence"].get("fusion")
        if not isinstance(fusion, dict):
            fusion = {}
        whale = ctx.get("whale_evidence")
        if not isinstance(whale, dict):
            whale = {}
        etf = ctx.get("etf_evidence")
        if not isinstance(etf, dict):
            etf = {} 
        liquidation = ctx.get("liquidation_evidence")
        if not isinstance(liquidation, dict):
            liquidation = {}
        sources = row["evidence"].get("sources") or []
        headline = next((s.get("headline") for s in sources if s.get("risk_candidates")), None)
        if not headline and sources:
            headline = sources[0].get("headline")
        lines.extend([
            f"<b>{escape(row['symbol'])} · {escape(row['market'])} · {escape(row['timeframe'])}</b>",
            f"AI bias: {escape(str(model.get('bias') or 'Unknown'))} | Confidence: {_number(model.get('confidence'))}/100",
            "<pre>" + escape("\n".join([
                "Price return: " + _number(ctx.get("return_1_candle_pct"), "%"),
                "Relative volume: " + _number(ctx.get("relative_volume_20_median"), "x"),
                "OI change (~1h): " + _number(ctx.get("oi_change_1h_pct"), "%"),
                "Settled funding (decimal): " + _number(ctx.get("settled_funding_rate"), precision=8),
            ])) + "</pre>",
            "Evidence assessment: " + escape(str(fusion.get("market_state") or "Unknown")[:80].replace("_"," ")),
            "Headline: " + escape(str(headline or "Unknown")[:200]),
            ("US spot ETF reported flow: " + _number(etf.get("net_flow_usd"), " USD") + " (" + escape(str(etf.get("trading_day") or "Unknown")[:10]) + ")" + ("; newer day unknown" if etf.get("newer_unknown_day") is True else "")
             if etf.get("status") == "provider_reported" else "US spot ETF reported flow: Unknown"),
            ("Whale Alert records (1h): " + _number(whale.get("observed_records")) + "; exchange net flow unknown"
             if whale.get("status") == "partial_observations" else "Whale exchange flow: Unknown"),
            "Actual liquidation: Unknown (global total)",
            ("Bybit reported records (1h): " + _number(liquidation.get("observed_records")) + "; coverage unknown"
             if liquidation.get("status") == "partial_observations" else "Bybit observed liquidation records: Unknown"),
            "Execution: NOT AUTHORIZED", "",
        ])
        if len(seen) == 3:
            break
    return "\n".join(lines) if seen else None
