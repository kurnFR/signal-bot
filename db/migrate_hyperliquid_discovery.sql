-- Immutable bounded public trade samples. Never aggregate overlapping samples.
CREATE TABLE IF NOT EXISTS hyperliquid_discovery_samples (
    id BIGINT AUTO_INCREMENT PRIMARY KEY,
    coin VARCHAR(30) NOT NULL,
    started_ms BIGINT NOT NULL,
    ended_ms BIGINT NOT NULL,
    receipt_hash CHAR(64) NOT NULL UNIQUE,
    payload JSON NOT NULL,
    INDEX idx_hl_discovery_coin(coin,ended_ms,id)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4;
