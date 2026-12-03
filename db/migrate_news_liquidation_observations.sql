-- Bybit public linear liquidation observations; never mix with legacy Binance rows.
CREATE TABLE IF NOT EXISTS news_liquidation_observations (
    id BIGINT AUTO_INCREMENT PRIMARY KEY,
    frame_key CHAR(64) NOT NULL,
    item_index INT UNSIGNED NOT NULL,
    symbol VARCHAR(20) NOT NULL,
    position_side ENUM('long','short') NOT NULL,
    executed_size DECIMAL(30,10) NOT NULL,
    bankruptcy_price DECIMAL(24,10) NOT NULL,
    event_ms BIGINT NOT NULL,
    source_ms BIGINT NOT NULL,
    received_ms BIGINT NOT NULL,
    UNIQUE KEY uq_news_liq_frame_item (frame_key,item_index),
    KEY idx_news_liq_symbol_event (symbol,event_ms,received_ms)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4;
