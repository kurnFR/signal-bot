"""Reserved event-driven strategy identities and catalog metadata.

The confirmation research engine is not a candle-rule runner. Never register
it (or its inverse aliases) in the executable strategy registry.
"""
OVERLAY_NAME = "news_ai_overlay"
RESEARCH_NAME = "news_ai_confirmation_research_v1"

def is_confirmation_research(name):
    if not isinstance(name,str):
        return False
    normalized=name.strip().lower()
    return normalized in {RESEARCH_NAME, "inverse_"+RESEARCH_NAME, RESEARCH_NAME+"_inv"}

def is_reserved_news_name(name):
    if not isinstance(name,str):
        return False
    normalized=name.strip().lower()
    return is_confirmation_research(normalized) or normalized in {
        OVERLAY_NAME, "inverse_"+OVERLAY_NAME, OVERLAY_NAME+"_inv"}

def event_strategy_catalog():
    return [
        {"id":OVERLAY_NAME,"displayName":"News AI Overlay","category":"Event-driven",
         "description":"Existing macro-event paper overlay. Controls are existing per-pair paper configurations; crypto watches remain observation-only.",
         "researchView":"News AI","paperControlView":"Paper Trading",
         "genericBacktest":False,"genericPromotion":False,"paperConfigSupported":True,
         "promotionEligible":False},
        {"id":RESEARCH_NAME,"displayName":"News AI Confirmation Research","category":"Event-driven research",
         "description":"Frozen reaction evidence, cost-aware historical simulation and permanent research archive. Not executable or validated for paper promotion.",
         "researchView":"News AI","paperControlView":None,
         "genericBacktest":False,"genericPromotion":False,"paperConfigSupported":False,
         "promotionEligible":False},
    ]
