-- Explicit isolated monitor selection, separate from spot tracked_wallets.
CREATE TABLE IF NOT EXISTS hyperliquid_monitor_selection (
    id TINYINT PRIMARY KEY,
    revision BIGINT UNSIGNED NOT NULL DEFAULT 0,
    wallets JSON NOT NULL,
    updated_at DATETIME(6) NULL,
    CHECK (id=1)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4;
INSERT IGNORE INTO hyperliquid_monitor_selection (id,revision,wallets) VALUES (1,0,'[]');
