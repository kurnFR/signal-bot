-- One terminal observation per risk evaluation, independent of paper execution.
CREATE TABLE IF NOT EXISTS news_risk_reactions (
    evaluation_id BIGINT NOT NULL PRIMARY KEY,
    observed_at DATETIME(6) NOT NULL,
    status VARCHAR(40) NOT NULL,
    result JSON NOT NULL,
    INDEX idx_news_reaction_status_time (status, observed_at),
    CONSTRAINT fk_news_reaction_evaluation FOREIGN KEY (evaluation_id)
      REFERENCES news_risk_evaluations(id) ON DELETE CASCADE
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4;

-- Index due-watch scans by disposition, timeframe and evaluation age.
ALTER TABLE news_risk_evaluations
    ADD INDEX IF NOT EXISTS idx_news_risk_due (status, timeframe, evaluated_at, id);
