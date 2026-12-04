"""Conservative news evidence grouping. No network access or claim verification."""
import re
import unicodedata
from urllib.parse import urlsplit, parse_qsl, urlencode

def headline_key(value):
    return " ".join(re.findall(r"\w+", unicodedata.normalize("NFKC", value or "").casefold()))

def article_key(value):
    """Strip only known tracking parameters; keep content-identifying parameters."""
    try:
        parts = urlsplit(value or "")
        if parts.scheme not in {"http", "https"} or not parts.hostname or parts.username or parts.password:
            return None
        host = parts.hostname.lower().removeprefix("www.")
        params = sorted((k, v) for k, v in parse_qsl(parts.query, keep_blank_values=True)
                        if not k.lower().startswith("utm_") and k.lower() not in {"fbclid", "gclid"})
        return host, parts.port, parts.path.rstrip("/") or "/", urlencode(params)
    except (TypeError, ValueError):
        return None

def group_news_evidence(events):
    """Collapse exact title/URL duplicates within a batch; never count them as corroboration."""
    groups = []
    for event in events:
        if event.get("category") != "crypto_news":
            groups.append([event])
            continue
        title = headline_key(event.get("headline"))
        url = article_key(event.get("url"))
        matches = [i for i, group in enumerate(groups) if group[0].get("category") == "crypto_news"
                   and any((title and title == headline_key(e.get("headline")))
                           or (url and url == article_key(e.get("url"))) for e in group)]
        if not matches:
            groups.append([event])
        else:
            first = matches[0]
            groups[first].append(event)
            for i in reversed(matches[1:]):
                groups[first].extend(groups.pop(i))
    return groups

def evidence_summary(group):
    hosts = sorted({key[0] for e in group if (key := article_key(e.get("url")))})
    return {"reports": len(group), "article_hosts": hosts, "verification": "unverified"}


def source_provenance(event):
    """Describe transport and claimed publisher; never certify a claim or domain."""
    import json
    raw = event.get("raw_payload")
    if isinstance(raw, (str, bytes)):
        try:
            raw = json.loads(raw)
        except (TypeError, ValueError):
            raw = None
    raw = raw if isinstance(raw, dict) else {}
    source = event.get("source")
    key = article_key(event.get("url"))
    host = key[0] if key else None
    if source == "cryptopanic":
        kind = "aggregated_report"
    elif source == "rss_news":
        kind = "media_feed_report"
    elif event.get("category") == "macro_calendar":
        kind = "calendar_provider_report"
    else:
        kind = "unknown_origin"
    feed = raw.get("source") if source == "rss_news" else None
    feed_key = article_key(feed) if isinstance(feed, str) else None
    return {"origin_kind": kind, "article_host": host,
            "feed_host": feed_key[0] if feed_key else None,
            "claim_verified": False, "independent_corroboration": None}
