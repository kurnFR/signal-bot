"""MariaDB persistence regression; use only the isolated test database."""
import uuid
from datetime import datetime, timezone
import pytest
from db.db import get_pool, insert_news_risk_evaluation, get_recent_news_risk_evaluations

def test_risk_snapshot_roundtrip_and_idempotence():
    # Inspect the actual selected database, not a caller's claimed environment.
    try:
        conn = get_pool().get_connection()
    except Exception:
        pytest.skip("MariaDB unavailable")
    symbol = "ZZRISK" + uuid.uuid4().hex[:10].upper()
    try:
        with conn.cursor() as cur:
            cur.execute("SELECT DATABASE()")
            if cur.fetchone()[0] != "signal_bot_test":
                pytest.skip("Requires isolated signal_bot_test database")
        def snapshot(key, status):
            return {"evaluation_key": key, "symbol": symbol, "market": "spot",
                    "timeframe": "1h", "candle_close_ms": None,
                    "evaluated_at": datetime(2026, 12, 3, 12),
                    "evidence": {"verification": "unverified", "market_context": None},
                    "model_output": None, "status": status}
        key = uuid.uuid4().hex * 2
        first = {**snapshot(key, "watch_only"), "model_output": {"bias": "short"}}
        first["evidence"]["sources"] = [{"id": 123, "category": "crypto_news"}]
        insert_news_risk_evaluation(first)
        insert_news_risk_evaluation({**first, "evidence": {"changed": True}})
        insert_news_risk_evaluation(snapshot(uuid.uuid4().hex * 2, "market_data_unavailable"))
        page = get_recent_news_risk_evaluations(1, symbol)
        assert len(page["evaluations"]) == 1
        assert page["next_before_id"] == page["evaluations"][0]["id"]
        older = get_recent_news_risk_evaluations(1, symbol, before_id=page["next_before_id"])
        assert older["next_before_id"] is None
        assert older["evaluations"][0]["evidence"] == first["evidence"]
        assert older["evaluations"][0]["evaluated_at"].endswith("+00:00")
        assert get_recent_news_risk_evaluations(10, symbol, "watch_only")["evaluations"] == older["evaluations"]
        from db.news_reactions import store_reaction
        evaluation_id = older["evaluations"][0]["id"]
        reaction = {"status": "aligned", "direction": "down", "execution_authorized": False}
        store_reaction(evaluation_id, 1_800_000_000_000, reaction)
        store_reaction(evaluation_id, 1_800_000_001_000, {"status": "opposed"})
        result = get_recent_news_risk_evaluations(10, symbol, "watch_only")["evaluations"][0]
        assert result["reaction"] == reaction
        from db.news_reactions import reaction_performance
        before = datetime.fromtimestamp(1_800_000_000 - 1, timezone.utc)
        after = datetime.fromtimestamp(1_800_000_000 + 1, timezone.utc)
        pending = reaction_performance(90, symbol, "1h", now=before)["totals"]
        assert pending["evaluations"] == 1 and pending["pending"] == 1
        assert pending["directional_alignment_pct"] is None
        report = reaction_performance(90, symbol, "1h", now=after)
        assert report["totals"]["evaluations"] == 1
        assert report["totals"]["aligned"] == 1
        assert report["totals"]["directional_alignment_pct"] == 100
        assert report["groups"][0]["symbol"] == symbol
        assert report["execution_authorized"] is False
        from db.news_source_reviews import store_source_review, list_source_reviews
        args = (evaluation_id, 123, 1, "test reviewer", "supports",
                "https://example.org/source", "specific claim", "excerpt", "scope")
        review = store_source_review(*args)
        assert review == store_source_review(*args)
        assert review["execution_authorized"] is False
        with pytest.raises(ValueError):
            store_source_review(evaluation_id, 999, *args[2:])
        history = list_source_reviews(evaluation_id)
        assert len(history["reviews"]) == 1
        assert history["reviews"][0]["reviewer_name"] == "test reviewer"
        assert history["review_kind"] == "operator_attestation"
        assert get_recent_news_risk_evaluations(10, symbol, "watch_only")["evaluations"][0]["evidence"] == first["evidence"]
    finally:
        # Cleanup only on the disposable test database.
        with conn.cursor() as cur:
            cur.execute("SELECT DATABASE()")
            if cur.fetchone()[0] == "signal_bot_test":
                cur.execute("DELETE FROM news_risk_evaluations WHERE symbol = %s", (symbol,))
                conn.commit()
        conn.close()
