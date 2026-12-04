-- Immutable first-observed publication versions; source text is not a verified claim.
CREATE TABLE IF NOT EXISTS news_primary_publications (
    id BIGINT AUTO_INCREMENT PRIMARY KEY,
    publication_key CHAR(64) NOT NULL,
    source VARCHAR(40) NOT NULL,
    scope VARCHAR(60) NOT NULL,
    url VARCHAR(2048) NOT NULL,
    headline VARCHAR(1000) NOT NULL,
    excerpt TEXT NOT NULL,
    published_at DATETIME(6) NOT NULL,
    retrieved_at DATETIME(6) NOT NULL,
    UNIQUE KEY uq_news_primary_publication (publication_key),
    KEY idx_primary_retrieved (retrieved_at,id),
    KEY idx_primary_published (published_at,id)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4;
