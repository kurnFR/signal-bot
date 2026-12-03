"""Match latest known publication versions conservatively, not claim truth."""
from ai.news_evidence import article_key, headline_key
from ai.news_risk import utc_timestamp
from datetime import timedelta

def publication_matches(event, publications, cutoff):
    event_date = utc_timestamp(event.get("published_at"))
    cutoff = utc_timestamp(cutoff)
    if event_date is None or cutoff is None or event_date > cutoff:
        return []
    key = article_key(event.get("url"))
    title = headline_key(event.get("headline"))
    versions = {}
    for publication in publications:
        published = utc_timestamp(publication.get("published_at"))
        retrieved = utc_timestamp(publication.get("retrieved_at"))
        official_key = article_key(publication.get("url"))
        if not official_key or published is None or retrieved is None or not published <= retrieved <= cutoff:
            continue
        identity = (publication["source"], official_key)
        version = (retrieved, publication["id"])
        if identity not in versions or version > versions[identity][0]:
            versions[identity] = (version, publication, published)
    candidates = []
    for (_, official_key), (version, publication, published) in versions.items():
        if abs(published-event_date) > timedelta(days=2):
            continue
        same_url = bool(key and key == official_key)
        same_title = bool(title and title == headline_key(publication.get("headline")))
        if not same_url and not same_title:
            continue
        rank = 2 if same_url and same_title else 1 if same_url else 0
        candidates.append((rank, version, {
            "publication_id": publication["id"], "source": publication["source"],
            "scope": publication["scope"], "url": publication["url"],
            "headline": publication["headline"], "excerpt": publication["excerpt"],
            "published_at": published.isoformat(), "retrieved_at": version[0].isoformat(),
            "match": "reference_and_title" if same_url and same_title else
                     "reference_only" if same_url else "title_only",
            "claim_verified": False, "execution_authorized": False}))
    return [item[2] for item in sorted(candidates, key=lambda x: x[:2], reverse=True)[:3]]
