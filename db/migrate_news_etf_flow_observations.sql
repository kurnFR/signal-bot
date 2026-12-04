-- Provider-reported US spot ETF net flows; preserve each poll's observed version.
CREATE TABLE IF NOT EXISTS news_etf_flow_observations (
    id BIGINT AUTO_INCREMENT PRIMARY KEY,
    asset ENUM('BTC','ETH') NOT NULL,
    trading_day DATE NOT NULL,
    received_ms BIGINT NOT NULL,
    net_flow_usd DECIMAL(30,8) NULL,
    UNIQUE KEY uq_news_etf_observation (asset,trading_day,received_ms),
    KEY idx_news_etf_asof (asset,received_ms,trading_day,id)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4;
