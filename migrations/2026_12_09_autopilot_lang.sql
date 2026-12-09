-- Autopilot weekly digest language (en / zh), set from the page the user subscribed on.
-- No default: older rows stay NULL so the worker infers their language from the first landing page.
-- Paste into Supabase SQL editor -> Run. Idempotent.
ALTER TABLE autopilot_subscriptions
    ADD COLUMN IF NOT EXISTS lang TEXT CHECK (lang IN ('en', 'zh'));
