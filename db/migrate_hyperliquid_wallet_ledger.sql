-- Immutable response receipts; overlapping pages are never summed as unique events.
CREATE TABLE IF NOT EXISTS hyperliquid_wallet_ledger_reads (
    id BIGINT AUTO_INCREMENT PRIMARY KEY,
    wallet CHAR(42) CHARACTER SET ascii COLLATE ascii_bin NOT NULL,
    start_ms BIGINT NOT NULL,
    end_ms BIGINT NOT NULL,
    received_ms BIGINT NOT NULL,
    receipt_hash CHAR(64) NOT NULL UNIQUE,
    payload JSON NOT NULL,
    INDEX idx_hl_ledger_wallet(wallet,received_ms,id)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4;
