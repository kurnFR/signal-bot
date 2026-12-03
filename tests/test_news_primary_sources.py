from datetime import datetime, timezone, timedelta
from unittest.mock import MagicMock
import pytest
from collectors.news_primary_sources import parse_feed, fetch_publications, FEEDS
from ai.news_primary_match import publication_matches

NOW = datetime(2026, 12, 3, 12, tzinfo=timezone.utc)
URL = "https://bitcoincore.org/en/example/"
TITLE = "Bitcoin Core security advisory"

def rss(url=URL, date="Thu, 03 Dec 2026 11:00:00 GMT"):
    return f"""<rss version="2.0"><channel><item><title>{TITLE}</title>
    <link>{url}</link><pubDate>{date}</pubDate><description>Official notice</description>
    </item></channel></rss>""".encode()

def test_fixed_source_parse_and_version_identity():
    rows = parse_feed("bitcoin_core", rss(), NOW)
    assert len(rows) == 1
    assert rows[0]["scope"] == "bitcoin_core_software"
    assert rows[0]["publication_key"] == parse_feed("bitcoin_core", rss(), NOW+timedelta(minutes=1))[0]["publication_key"]
    assert rows[0]["retrieved_at"] == NOW.replace(tzinfo=None)

@pytest.mark.parametrize("url", ["https://bitcoincore.org.evil.example/a", "http://bitcoincore.org/a",
                                 "https://user@bitcoincore.org/a", "https://bitcoincore.org:8080/a"])
def test_reject_untrusted_links(url):
    assert parse_feed("bitcoin_core", rss(url), NOW) == []

def test_future_and_old_publications_rejected():
    assert parse_feed("bitcoin_core", rss(date="Thu, 03 Dec 2026 13:00:00 GMT"), NOW) == []
    assert parse_feed("bitcoin_core", rss(date="Mon, 01 Jun 2026 11:00:00 GMT"), NOW) == []

def test_unsafe_xml_and_invalid_feed():
    with pytest.raises(ValueError):
        parse_feed("bitcoin_core", b'<!DOCTYPE rss [<!ENTITY x "unsafe">]><rss/>', NOW)
    with pytest.raises(ValueError):
        parse_feed("bitcoin_core", b"<html/>", NOW)

def test_transport_uses_only_fixed_url_and_refuses_redirect():
    session = MagicMock()
    response = session.get.return_value.__enter__.return_value
    response.status_code = 302
    with pytest.raises(ValueError):
        fetch_publications("bitcoin_core", session)
    assert session.get.call_args.args == (FEEDS["bitcoin_core"].url,)
    assert session.get.call_args.kwargs["allow_redirects"] is False
    response.iter_content.assert_not_called()

def test_matching_does_not_verify_claim_or_use_future_retrieval():
    row = {**parse_feed("bitcoin_core", rss(), NOW)[0], "id": 7}
    event = {"url": URL, "headline": "Unrelated claim", "published_at": NOW}
    match = publication_matches(event, [row], NOW)
    assert match[0]["match"] == "reference_only"
    assert match[0]["claim_verified"] is False
    assert match[0]["execution_authorized"] is False
    assert publication_matches(event, [{**row,"retrieved_at": NOW+timedelta(seconds=1)}], NOW) == []
    assert publication_matches({**event,"url":"https://other.example/a"}, [row], NOW) == []
    assert publication_matches({**event,"url":None,"headline":TITLE}, [row], NOW)[0]["match"] == "title_only"


def test_latest_available_revision_supersedes_old_headline():
    original = {**parse_feed("bitcoin_core", rss(), NOW)[0], "id":7}
    revised = {**original, "id":8, "headline":"Corrected advisory",
               "retrieved_at": NOW+timedelta(minutes=1)}
    event = {"headline":TITLE, "url":URL, "published_at":NOW}
    assert publication_matches(event, [revised, original], NOW)[0]["match"] == "reference_and_title"
    matches = publication_matches(event, [original, revised], NOW+timedelta(minutes=2))
    assert len(matches) == 1 and matches[0]["publication_id"] == 8
    assert matches[0]["match"] == "reference_only"
    assert publication_matches({**event,"url":None}, [original,revised], NOW+timedelta(minutes=2)) == []

def test_reference_match_prioritized_over_title_only():
    row = {**parse_feed("bitcoin_core", rss(), NOW)[0], "id":7}
    title_only = {**row,"id":8,"url":"https://bitcoincore.org/other/"}
    event = {"headline":TITLE,"url":URL,"published_at":NOW}
    assert publication_matches(event,[title_only,row],NOW)[0]["publication_id"] == 7
