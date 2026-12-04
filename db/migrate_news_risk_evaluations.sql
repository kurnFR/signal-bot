-- Append-only News AI evaluation evidence; no trade authorization.
CREATE TABLE IF NOT EXISTS news_risk_evaluations (
    id BIGINT AUTO_INCREMENT PRIMARY KEY,
    evaluation_key CHAR(64) NOT NULL,
    symbol VARCHAR(20) NOT NULL,
    market VARCHAR(10) NOT NULL,
    timeframe VARCHAR(5) NOT NULL,
    candle_close_ms BIGINT NULL,
    evaluated_at DATETIME(6) NOT NULL,
    evidence JSON NOT NULL,
    model_output JSON NULL,
    status VARCHAR(40) NOT NULL,
    UNIQUE KEY uq_news_risk_evaluation (evaluation_key),
    INDEX idx_news_risk_symbol_time (symbol, evaluated_at),
    INDEX idx_news_risk_time (evaluated_at)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4;
