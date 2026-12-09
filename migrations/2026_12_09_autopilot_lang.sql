-- Autopilot weekly digest language (en / zh), set from the page the user subscribed on.
-- Paste into Supabase SQL editor -> Run. Idempotent.
ALTER TABLE autopilot_subscriptions
    ADD COLUMN IF NOT EXISTS lang TEXT NOT NULL DEFAULT 'en'
    CHECK (lang IN ('en', 'zh'));
