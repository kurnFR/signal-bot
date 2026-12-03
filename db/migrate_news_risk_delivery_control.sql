-- Risk alerts require explicit operator opt-in; NULL inherits disabled.
ALTER TABLE news_ai_settings
    ADD COLUMN IF NOT EXISTS risk_telegram_enabled TINYINT NULL;
