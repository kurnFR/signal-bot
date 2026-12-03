"""Match publication references conservatively, not arbitrary claim truth."""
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
    candidates = []
    for publication in publications:
        published = utc_timestamp(publication.get("published_at"))
        retrieved = utc_timestamp(publication.get("retrieved_at"))
        if published is None or retrieved is None or not published <= retrieved <= cutoff:
            continue
        if abs(published-event_date) > timedelta(days=2):
            continue
        official_key = article_key(publication.get("url"))
        if not official_key:
            continue
        same_url = bool(key and key == official_key)
        same_title = bool(title and title == headline_key(publication.get("headline")))
        if not same_url and not same_title:
            continue
        identity = (publication["source"], official_key)
        match = {"publication_id": publication["id"], "source": publication["source"],
                      "scope": publication["scope"], "url": publication["url"],
                      "headline": publication["headline"], "excerpt": publication["excerpt"],
                      "published_at": published.isoformat(), "retrieved_at": retrieved.isoformat(),
                      "match": "reference_and_title" if same_url and same_title else
                               "reference_only" if same_url else "title_only",
                      "claim_verified": False, "execution_authorized": False}
        # Prefer exact reference matches over title-only matches, then the latest
        # available version. Input order must not affect evidence selection.
        rank = 2 if same_url and same_title else 1 if same_url else 0
        candidates.append((rank, retrieved, publication["id"], identity, match))
    found, seen = [], set()
    for _, _, _, identity, match in sorted(candidates, key=lambda x: x[:3], reverse=True):
        if identity not in seen:
            seen.add(identity)
            found.append(match)
        if len(found) == 3:
            break
    return found
