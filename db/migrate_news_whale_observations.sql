-- Provider-labelled alert observations, not comprehensive exchange net flow.
CREATE TABLE IF NOT EXISTS news_whale_observations (
    id BIGINT AUTO_INCREMENT PRIMARY KEY,
    blockchain VARCHAR(20) NOT NULL,
    tx_hash CHAR(64) NOT NULL,
    asset ENUM('BTC','ETH') NOT NULL,
    event_ms BIGINT NOT NULL,
    received_ms BIGINT NOT NULL,
    direction VARCHAR(32) NOT NULL,
    from_kind VARCHAR(20) NOT NULL,
    to_kind VARCHAR(20) NOT NULL,
    reported_quantity DECIMAL(38,18) NOT NULL,
    reported_value_usd DECIMAL(30,2) NOT NULL,
    UNIQUE KEY uq_news_whale_tx (blockchain,tx_hash,asset),
    KEY idx_news_whale_asof (asset,event_ms,received_ms)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4;
