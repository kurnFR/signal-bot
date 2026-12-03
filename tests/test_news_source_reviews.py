from unittest.mock import MagicMock
import pytest
from db import news_source_reviews as reviews
from web.app import _role_allowed

VALUES = ("supports", "https://example.org/statement", "Specific claim", "Evidence excerpt", "Reviewed scope")

@pytest.mark.parametrize("url", ["http://example.org", "https://u:p@example.org", "https://example.org:8443/a",
                               "javascript:alert(1)", "https://example.org/ a", "https://"])
def test_reject_invalid_reference(url):
    with pytest.raises(ValueError):
        reviews.validate_review("supports", url, *VALUES[2:])

def test_review_validation_rejects_empty_or_unrecognized_outcome():
    with pytest.raises(ValueError):
        reviews.validate_review("verified", *VALUES[1:])
    with pytest.raises(ValueError):
        reviews.validate_review(*VALUES[:3], " ", VALUES[4])
    assert reviews.validate_review(*VALUES) == VALUES

def test_review_write_bound_to_original_crypto_event(monkeypatch):
    conn = MagicMock()
    cur = conn.cursor.return_value.__enter__.return_value
    cur.fetchone.side_effect = [{"evidence": {"sources": [{"id": 3, "category": "crypto_news"}]}}, {"id": 19}]
    monkeypatch.setattr(reviews, "get_pool", lambda: MagicMock(get_connection=lambda: conn))
    result = reviews.store_source_review(7, 3, 2, "reviewer", *VALUES)
    assert result == {"id": 19, "review_kind": "operator_attestation", "execution_authorized": False}
    args = cur.execute.call_args_list[1].args
    assert "ON DUPLICATE KEY" in args[0]
    assert args[1][1:5] == (7, 3, 2, "reviewer")
    conn.commit.assert_called_once()

def test_cross_event_review_rejected(monkeypatch):
    conn = MagicMock()
    cur = conn.cursor.return_value.__enter__.return_value
    cur.fetchone.return_value = {"evidence": {"sources": [{"id": 3, "category": "crypto_news"}]}}
    monkeypatch.setattr(reviews, "get_pool", lambda: MagicMock(get_connection=lambda: conn))
    with pytest.raises(ValueError):
        reviews.store_source_review(7, 4, 2, "reviewer", *VALUES)
    conn.commit.assert_not_called()

def test_review_admin_only():
    path = "/api/news/risk-reviews/7"
    for method in ("GET","POST"):
        assert _role_allowed(method,path,"admin")
        assert not _role_allowed(method,path,"trader")
        assert not _role_allowed(method,path,"viewer")
