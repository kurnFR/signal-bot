"""Build an immutable risk evaluation snapshot, separate from trade authorization."""
import hashlib
import json
from datetime import datetime, timezone
from ai.news_evidence import group_news_evidence, evidence_summary, source_provenance
from ai.news_risk import risk_categories, utc_timestamp
from ai.news_evidence_fusion import fuse_evidence
from ai.news_claim_verification import verify_publication_attribution

def build_risk_evaluation(symbol, market, timeframe, events, context, parsed, min_confidence):
    now = datetime.now(timezone.utc)
    crypto = any(e.get("category") == "crypto_news" for e in events)
    shock = bool(context and (context.get("price_shock_candidate") or context.get("volume_shock_candidate")))
    if context is None:
        status = "market_data_unavailable"
    elif parsed is None:
        status = "model_output_unavailable"
    elif crypto or shock or parsed.get("trade_timing") == "wait_for_reaction":
        status = "watch_only"
    elif parsed["bias"] == "neutral" or parsed["confidence"] < min_confidence:
        status = "no_directional_signal"
    else:
        status = "model_candidate"
    candle_close = context.get("candle_close_ms") if context else None
    ids = sorted({int(e["id"]) for e in events})
    # One first-observed snapshot per event batch, target and candle (including missing context).
    key = hashlib.sha256(json.dumps([symbol, market, timeframe, ids, candle_close, status],
                                    separators=(",", ":")).encode()).hexdigest()
    sources = []
    for group in group_news_evidence(events):
        for event in group:
            published = utc_timestamp(event.get("published_at"))
            scheduled = utc_timestamp(event.get("scheduled_at"))
            sources.append({"id": event["id"], "source": event.get("source"),
                            "category": event.get("category"), "headline": event.get("headline"),
                            "published_at": published.isoformat() if published else None,
                            "scheduled_at": scheduled.isoformat() if scheduled else None,
                            "risk_candidates": risk_categories(event.get("headline")),
                            "group_evidence": evidence_summary(group),
                            "provenance": source_provenance(event),
                            "primary_matches": event.get("primary_matches", []),
                            "publication_verification": verify_publication_attribution(event, now)})
    return {"evaluation_key": key, "symbol": symbol, "market": market, "timeframe": timeframe,
            "candle_close_ms": candle_close, "evaluated_at": now.replace(tzinfo=None),
            "evidence": {"event_ids": ids, "sources": sources, "market_context": context,
                         "min_confidence": min_confidence, "actual_liquidations": None,
                         "fusion": fuse_evidence(events, context),
                         "liquidation_evidence": context.get("liquidation_evidence") if context else None,
                         "etf_evidence": context.get("etf_evidence") if context else None,
                         "whale_evidence": context.get("whale_evidence") if context else None,
                         "verification": "unverified" if crypto else "not_assessed"},
            "model_output": parsed, "status": status}
