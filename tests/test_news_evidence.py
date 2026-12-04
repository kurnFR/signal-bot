from ai.news_evidence import article_key, group_news_evidence, evidence_summary

def event(title, url, category="crypto_news"):
    return {"headline": title, "url": url, "category": category}

def test_tracking_parameters_and_content_identity():
    assert article_key("https://www.example.com/a?id=1&utm_source=x#top") == article_key("https://example.com/a/?id=1")
    assert article_key("https://example.com/a?id=1") != article_key("https://example.com/a?id=2")
    assert article_key("file:///tmp/a") is None
    assert article_key("https://user:pass@example.com/a") is None

def test_duplicate_headlines_across_hosts_not_verified():
    groups = group_news_evidence([event("BTC: quantum risk", "https://a.example/1"),
                                  event("btc quantum risk!", "https://b.example/2")])
    assert len(groups) == 1
    assert evidence_summary(groups[0]) == {"reports": 2, "article_hosts": ["a.example", "b.example"], "verification": "unverified"}

def test_bridge_merges_groups():
    groups = group_news_evidence([event("A", "https://a.example/1"),
                                  event("B", "https://b.example/2"),
                                  event("A", "https://b.example/2")])
    assert len(groups) == 1 and len(groups[0]) == 3

def test_macro_not_deduplicated_and_distinct_crypto_kept():
    groups = group_news_evidence([event("CPI", None, "macro_calendar"),
                                  event("CPI", None, "macro_calendar"),
                                  event("Bitcoin rises", None),
                                  event("Bitcoin falls", None)])
    assert len(groups) == 4


def test_source_provenance_does_not_certify_publisher():
    from ai.news_evidence import source_provenance
    event = {"category": "crypto_news", "source": "rss_news",
             "url": "https://example.com/article", "raw_payload": '{"source":"https://feed.example/rss"}'}
    p = source_provenance(event)
    assert p == {"origin_kind": "media_feed_report", "article_host": "example.com",
                 "feed_host": "feed.example", "claim_verified": False,
                 "independent_corroboration": None}
    event.update(source="cryptopanic", raw_payload={"verified": True, "source": "https://official.example"})
    p = source_provenance(event)
    assert p["origin_kind"] == "aggregated_report"
    assert p["claim_verified"] is False
    assert p["feed_host"] is None
    assert source_provenance({"source":"unknown", "raw_payload":"broken"})["origin_kind"] == "unknown_origin"
