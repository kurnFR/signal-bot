"""Verify narrowly scoped publication attribution, not the truth of arbitrary news.

Exact text comparison intentionally preserves punctuation, numbers and case.
Only already archived allowlisted source observations known by cutoff are used.
"""
from urllib.parse import urlsplit
from ai.news_risk import utc_timestamp
from collectors.news_primary_sources import FEEDS

RULESET="news_publication_attribution_v1"

def _text(v):
    return " ".join(v.split()) if isinstance(v,str) and len(v)<=1000 else ""

def _url(v):
    if not isinstance(v,str) or not v or len(v)>2048 or any(c.isspace() or ord(c)<32 for c in v) or "\\" in v:
        return None
    try:
        p=urlsplit(v)
        if p.scheme!="https" or not p.hostname or p.username or p.password or p.port not in (None,443):
            return None
        # Do not merge different content paths, query strings or fragments.
        return v
    except ValueError:
        return None

def verify_publication_attribution(event, cutoff):
    result={"ruleset":RULESET,"scope":"exact_archived_publication_headline",
            "status":"unverified","publication_ids":[],"publication_attribution_confirmed":False,
            "claim_verified":False,"execution_authorized":False}
    if not isinstance(event,dict) or event.get("category")!="crypto_news":
        return {**result,"status":"unsupported_claim_type"}
    cutoff=utc_timestamp(cutoff)
    published=utc_timestamp(event.get("published_at"))
    url=_url(event.get("url"))
    headline=_text(event.get("headline"))
    matches=event.get("primary_matches")
    if not cutoff or not published or published>cutoff or not url or not headline or not isinstance(matches,list):
        return result
    supports=set()
    mismatches=set()
    for p in matches:
        if not isinstance(p,dict) or not isinstance(p.get("source"),str):
            continue
        feed=FEEDS.get(p["source"])
        ident=p.get("publication_id")
        seen=utc_timestamp(p.get("retrieved_at"))
        original=utc_timestamp(p.get("published_at"))
        if (feed is None or p.get("scope")!=feed.scope or _url(p.get("url"))!=url
                or urlsplit(url).hostname!=feed.host or type(ident) is not int or ident<=0
                or not seen or not original or not original<=seen<=cutoff):
            continue
        title=_text(p.get("headline"))
        if not title:
            continue
        if title==headline:
            supports.add(ident)
        else:
            mismatches.add(ident)
    result["publication_ids"]=sorted(supports|mismatches)
    if mismatches:
        result["status"]="publication_metadata_conflict" if supports else "publication_headline_mismatch"
    elif supports:
        result["status"]="archived_headline_confirmed"
        result["publication_attribution_confirmed"]=True
    return result

def summarize_operator_reviews(rows):
    """Group exact claim text by event; never resolve disagreement by voting."""
    result={"ruleset":"news_operator_review_conflict_v1","status":"no_reviews",
            "claims":[],"claim_verified":False,"execution_authorized":False}
    if len(rows)>200:
        return {**result,"status":"review_limit_exceeded"}
    groups={}
    for row in rows:
        if not isinstance(row,dict):
            return {**result,"status":"invalid_reviews"}
        event=row.get("event_id")
        text=_text(row.get("claim_text"))
        ident=row.get("id")
        outcome=row.get("outcome")
        if type(event) is not int or event<=0 or type(ident) is not int or ident<=0 or not text or outcome not in ("supports","contradicts","inconclusive"):
            return {**result,"status":"invalid_reviews"}
        entry=groups.setdefault((event,text),{"event_id":event,"claim_text":text,"review_ids":set(),"outcomes":set()})
        entry["review_ids"].add(ident)
        entry["outcomes"].add(outcome)
    for key,group in sorted(groups.items()):
        outcomes=group["outcomes"]
        status=("conflicting_attestations" if {"supports","contradicts"}<=outcomes else
                "contradicted_by_operator" if "contradicts" in outcomes else
                "operator_support_only" if "supports" in outcomes else "inconclusive")
        result["claims"].append({**group,"review_ids":sorted(group["review_ids"]),"outcomes":sorted(outcomes),"status":status})
    result["status"]="reviews_present" if groups else "no_reviews"
    return result
