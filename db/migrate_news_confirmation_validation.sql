-- Server-timed pre-registration; no paper promotion or trading authorization.
CREATE TABLE IF NOT EXISTS news_confirmation_validation_plans (
    id BIGINT AUTO_INCREMENT PRIMARY KEY,
    development_run_id BIGINT NOT NULL UNIQUE,
    protocol_hash CHAR(64) NOT NULL UNIQUE,
    protocol JSON NOT NULL,
    registered_at DATETIME(6) NOT NULL,
    registered_by BIGINT NOT NULL,
    starts_at DATETIME(6) NOT NULL,
    ends_at DATETIME(6) NOT NULL,
    result_hash CHAR(64) NULL,
    result JSON NULL,
    finalized_at DATETIME(6) NULL,
    finalized_by BIGINT NULL,
    INDEX idx_news_validation_ends (ends_at,id),
    CONSTRAINT fk_news_validation_development FOREIGN KEY (development_run_id)
        REFERENCES news_confirmation_research_runs(id) ON DELETE RESTRICT,
    CHECK (registered_at < starts_at AND starts_at < ends_at)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4;
