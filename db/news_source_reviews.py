"""Human source reviews, not independent machine verification or trade approval."""
import hashlib
import json
from urllib.parse import urlsplit
from db.db import get_pool, _owned_cursor
from ai.news_claim_verification import summarize_operator_reviews

def validate_review(outcome, reference_url, claim_text, evidence_excerpt, rationale):
    if outcome not in {"supports", "contradicts", "inconclusive"}:
        raise ValueError("Invalid review outcome")
    fields = [(reference_url, 2048), (claim_text, 1000), (evidence_excerpt, 2000), (rationale, 2000)]
    if any(not isinstance(v, str) or not v.strip() or len(v) > limit for v, limit in fields):
        raise ValueError("Review fields are required and must fit their length limits")
    try:
        p = urlsplit(reference_url)
        if (p.scheme != "https" or not p.hostname or p.username or p.password
                or p.port not in (None, 443) or any(c.isspace() or ord(c) < 32 for c in reference_url)
                or "\\" in reference_url):
            raise ValueError
    except ValueError:
        raise ValueError("Reference must be a plain HTTPS URL without credentials") from None
    return (outcome, reference_url, claim_text.strip(), evidence_excerpt.strip(), rationale.strip())

def store_source_review(evaluation_id, event_id, reviewer_id, reviewer_name, outcome,
                        reference_url, claim_text, evidence_excerpt, rationale):
    values = validate_review(outcome, reference_url, claim_text, evidence_excerpt, rationale)
    if any(type(v) is not int or v <= 0 for v in (evaluation_id, event_id, reviewer_id)):
        raise ValueError("Invalid review identity")
    key = hashlib.sha256(json.dumps([evaluation_id, event_id, reviewer_id, *values],
                                    ensure_ascii=False, separators=(",", ":")).encode()).hexdigest()
    conn = get_pool().get_connection()
    with _owned_cursor(conn, dictionary=True) as cur:
        cur.execute("SELECT evidence FROM news_risk_evaluations WHERE id=%s FOR UPDATE", (evaluation_id,))
        row = cur.fetchone()
        if not row:
            raise LookupError("Evaluation not found")
        evidence = row["evidence"]
        if isinstance(evidence, (str, bytes)):
            evidence = json.loads(evidence)
        # Bind review to a particular original crypto report, not the entire batch.
        if not any(s.get("id") == event_id and s.get("category") == "crypto_news"
                   for s in evidence.get("sources", []) if isinstance(s, dict)):
            raise ValueError("Event is not a crypto source in this evaluation")
        cur.execute("""
            INSERT INTO news_risk_source_reviews
              (review_key,evaluation_id,event_id,reviewer_id,reviewer_name,reviewed_at,
               outcome,reference_url,claim_text,evidence_excerpt,rationale)
            VALUES (%s,%s,%s,%s,%s,UTC_TIMESTAMP(6),%s,%s,%s,%s,%s)
            ON DUPLICATE KEY UPDATE review_key=VALUES(review_key)
        """, (key, evaluation_id, event_id, reviewer_id, str(reviewer_name)[:100], *values))
        cur.execute("SELECT id FROM news_risk_source_reviews WHERE review_key=%s", (key,))
        review_id = cur.fetchone()["id"]
        conn.commit()
    return {"id": review_id, "review_kind": "operator_attestation", "execution_authorized": False}

def list_source_reviews(evaluation_id, before_id=None, limit=50):
    params = [evaluation_id]
    where = "evaluation_id=%s"
    if before_id is not None:
        where += " AND id < %s"
        params.append(before_id)
    limit = max(1, min(int(limit), 100))
    with _owned_cursor(get_pool().get_connection(), dictionary=True) as cur:
        cur.execute("SELECT id,event_id,reviewer_name,reviewed_at,outcome,reference_url,"
                    "claim_text,evidence_excerpt,rationale FROM news_risk_source_reviews WHERE "
                    + where + " ORDER BY id DESC LIMIT %s", (*params, limit+1))
        rows = cur.fetchall()
        # Separate bounded scan of all reviews, never infer consensus from one page.
        cur.execute("SELECT id,event_id,claim_text,outcome FROM news_risk_source_reviews WHERE evaluation_id=%s ORDER BY id LIMIT 201", (evaluation_id,))
        assessment = summarize_operator_reviews(cur.fetchall())
    more = len(rows) > limit
    rows = rows[:limit]
    for row in rows:
        row["reviewed_at"] = row["reviewed_at"].isoformat() + "Z"
    return {"reviews": rows, "next_before_id": rows[-1]["id"] if more else None,
            "claim_assessment": assessment,
            "review_kind": "operator_attestation", "execution_authorized": False}
