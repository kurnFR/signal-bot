-- Public perpetual fills and account state stay separate from spot swap accounting.
CREATE TABLE IF NOT EXISTS hyperliquid_wallet_fills (
    wallet CHAR(42) CHARACTER SET ascii COLLATE ascii_bin NOT NULL,
    tid BIGINT UNSIGNED NOT NULL,
    coin VARCHAR(30) NOT NULL,
    event_ms BIGINT NOT NULL,
    received_ms BIGINT NOT NULL,
    payload_hash CHAR(64) NOT NULL,
    payload JSON NOT NULL,
    PRIMARY KEY(wallet,tid),
    INDEX idx_hl_wallet_event(wallet,event_ms),
    INDEX idx_hl_coin_event(coin,event_ms)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4;
CREATE TABLE IF NOT EXISTS hyperliquid_wallet_reads (
    id BIGINT AUTO_INCREMENT PRIMARY KEY,
    wallet CHAR(42) CHARACTER SET ascii COLLATE ascii_bin NOT NULL,
    received_ms BIGINT NOT NULL,
    fills_start_ms BIGINT NOT NULL,
    fills_end_ms BIGINT NOT NULL,
    returned_count INT UNSIGNED NOT NULL,
    excluded_count INT UNSIGNED NOT NULL,
    response_cap_reached TINYINT NOT NULL,
    position_snapshot JSON NOT NULL,
    INDEX idx_hl_wallet_read(wallet,received_ms,id)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4;
