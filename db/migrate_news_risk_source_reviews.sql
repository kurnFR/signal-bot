-- Append-only human evidence review; not a verification or execution override.
CREATE TABLE IF NOT EXISTS news_risk_source_reviews (
    id BIGINT AUTO_INCREMENT PRIMARY KEY,
    review_key CHAR(64) NOT NULL,
    evaluation_id BIGINT NOT NULL,
    event_id BIGINT NOT NULL,
    reviewer_id BIGINT NOT NULL,
    reviewer_name VARCHAR(100) NOT NULL,
    reviewed_at DATETIME(6) NOT NULL,
    outcome VARCHAR(20) NOT NULL CHECK (outcome IN ('supports','contradicts','inconclusive')),
    reference_url VARCHAR(2048) NOT NULL,
    claim_text VARCHAR(1000) NOT NULL,
    evidence_excerpt VARCHAR(2000) NOT NULL,
    rationale VARCHAR(2000) NOT NULL,
    UNIQUE KEY uq_news_risk_review (review_key),
    INDEX idx_news_risk_review_eval (evaluation_id, id),
    CONSTRAINT fk_news_risk_review_eval FOREIGN KEY (evaluation_id)
        REFERENCES news_risk_evaluations(id) ON DELETE CASCADE
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4;
