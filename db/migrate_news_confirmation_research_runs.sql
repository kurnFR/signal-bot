-- Research history is deliberately not a promotable backtest_runs record.
CREATE TABLE IF NOT EXISTS news_confirmation_research_runs (
    id BIGINT AUTO_INCREMENT PRIMARY KEY,
    run_key CHAR(64) NOT NULL UNIQUE,
    strategy_name VARCHAR(50) NOT NULL DEFAULT 'news_ai_confirmation_research_v1',
    symbol VARCHAR(20) NOT NULL,
    market ENUM('spot','futures') NOT NULL,
    timeframe VARCHAR(5) NOT NULL,
    cutoff_ms BIGINT NOT NULL,
    saved_by BIGINT NOT NULL,
    saved_at DATETIME(6) NOT NULL,
    report JSON NOT NULL,
    INDEX idx_news_research_scope (symbol,market,timeframe,id),
    CHECK (strategy_name = 'news_ai_confirmation_research_v1')
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4;
