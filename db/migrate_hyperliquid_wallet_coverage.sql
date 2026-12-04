-- Preserve observed interval gaps and previous response truncation explicitly.
ALTER TABLE hyperliquid_wallet_reads
    ADD COLUMN IF NOT EXISTS prior_gap_ms BIGINT NULL,
    ADD COLUMN IF NOT EXISTS previous_capped TINYINT NULL;
