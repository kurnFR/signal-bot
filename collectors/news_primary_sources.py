"""Fixed-source primary publication retrieval. Never fetch links supplied by news or AI."""
from dataclasses import dataclass
from datetime import datetime, timezone, timedelta
from email.utils import parsedate_to_datetime
import hashlib
import time
import xml.etree.ElementTree as ET
from urllib.parse import urlsplit
import requests
from ai.news_evidence import article_key

@dataclass(frozen=True)
class Feed:
    url: str
    host: str
    scope: str

FEEDS = {
    "bitcoin_core": Feed("https://bitcoincore.org/en/announcements.xml", "bitcoincore.org", "bitcoin_core_software"),
    "fed_monetary": Feed("https://www.federalreserve.gov/feeds/press_monetary.xml", "www.federalreserve.gov", "us_monetary_policy"),
}
MAX_BYTES = 1024 * 1024
MAX_ITEMS = 100

def parse_feed(source, payload, retrieved_at):
    feed = FEEDS[source]
    if len(payload) > MAX_BYTES:
        raise ValueError("Feed exceeds size limit")
    xml = payload.decode("utf-8-sig")
    if "<!DOCTYPE" in xml.upper() or "<!ENTITY" in xml.upper():
        raise ValueError("Unsafe XML declarations")
    root = ET.fromstring(xml)
    if root.tag != "rss" or root.find("channel") is None:
        raise ValueError("Unsupported feed format")
    rows = []
    for item in root.findall("./channel/item")[:MAX_ITEMS]:
        title = (item.findtext("title") or "").strip()
        link = (item.findtext("link") or "").strip()
        summary = (item.findtext("description") or "").strip()[:4000]
        try:
            p = urlsplit(link)
            if (p.scheme != "https" or p.hostname != feed.host or p.username or p.password
                    or p.port not in (None,443) or not article_key(link)
                    or any(c.isspace() or ord(c) < 32 for c in link) or "\\" in link):
                continue
            published = parsedate_to_datetime(item.findtext("pubDate") or "")
            if published.tzinfo is None:
                continue
            published = published.astimezone(timezone.utc)
            if published > retrieved_at or retrieved_at - published > timedelta(days=30):
                continue
        except (ValueError, TypeError, OverflowError):
            continue
        if not title or len(title) > 1000 or len(link) > 2048:
            continue
        digest = hashlib.sha256(repr((source, link, title, summary, published.isoformat())).encode()).hexdigest()
        rows.append({"publication_key": digest, "source": source, "scope": feed.scope,
                     "url": link, "headline": title, "excerpt": summary,
                     "published_at": published.replace(tzinfo=None),
                     "retrieved_at": retrieved_at.replace(tzinfo=None)})
    return rows

def fetch_publications(source, session=None):
    feed = FEEDS[source]
    own = session is None
    session = requests.Session() if own else session
    try:
        if own:
            session.trust_env = False
        start = time.monotonic()
        with session.get(feed.url, timeout=(5, 10), allow_redirects=False, stream=True,
                         headers={"User-Agent": "SignalBot primary evidence collector"}) as response:
            if response.status_code != 200:
                raise ValueError("Primary feed unavailable")
            payload = bytearray()
            for chunk in response.iter_content(chunk_size=16384):
                payload.extend(chunk)
                if len(payload) > MAX_BYTES or time.monotonic() - start > 25:
                    raise ValueError("Feed retrieval limit exceeded")
        return parse_feed(source, bytes(payload), datetime.now(timezone.utc))
    finally:
        if own:
            session.close()


def poll_once():
    from db.news_primary_publications import store_publications
    from db.db import heartbeat
    errors = []
    for source in FEEDS:
        try:
            rows = fetch_publications(source)
            store_publications(rows)
            heartbeat("news_primary_" + source, detail=f"{len(rows)} publications received")
        except Exception as exc:
            errors.append(source)
            heartbeat("news_primary_" + source, status="error", detail=type(exc).__name__)
    heartbeat("news_primary_sources", status="error" if errors else "ok",
              detail="Unavailable: " + ",".join(errors) if errors else "Primary feeds polled")

def run():
    from db.service_control import pause_gate
    from db.db import heartbeat
    import os
    interval = 900
    while True:
        if pause_gate("news_ai", "news_primary_sources", interval):
            continue
        start = time.monotonic()
        if os.getenv("NEWS_PRIMARY_SOURCES_ENABLED", "").strip() == "1":
            poll_once()
        else:
            heartbeat("news_primary_sources", detail="Primary feed retrieval disabled")
        time.sleep(max(0, interval - (time.monotonic() - start)))
