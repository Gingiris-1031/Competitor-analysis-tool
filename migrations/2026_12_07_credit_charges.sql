-- Multi-credit charges with idempotent refunds (data Supabase project, the
-- balance authority for profiles.credits_balance). One row per charge lets a
-- failed job be refunded exactly once, from any machine.

CREATE TABLE IF NOT EXISTS public.credit_charges (
    id TEXT PRIMARY KEY,
    user_id UUID NOT NULL,
    amount INTEGER NOT NULL CHECK (amount > 0),
    reason TEXT NOT NULL,
    surface TEXT NOT NULL DEFAULT 'web',
    refunded_amount INTEGER NOT NULL DEFAULT 0
        CHECK (refunded_amount >= 0 AND refunded_amount <= amount),
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    refunded_at TIMESTAMPTZ
);

CREATE INDEX IF NOT EXISTS credit_charges_user_created_idx
    ON public.credit_charges (user_id, created_at DESC);

ALTER TABLE public.credit_charges ENABLE ROW LEVEL SECURITY;
REVOKE ALL ON public.credit_charges FROM anon, authenticated;
GRANT SELECT, INSERT, UPDATE ON public.credit_charges TO service_role;

-- Returns the remaining balance, or NULL when the balance is insufficient.
-- Replaying the same charge id never charges twice.
CREATE OR REPLACE FUNCTION public.charge_credits(
    p_charge_id TEXT,
    p_user_id UUID,
    p_amount INTEGER,
    p_reason TEXT,
    p_surface TEXT DEFAULT 'web'
)
RETURNS INTEGER
LANGUAGE plpgsql
SECURITY DEFINER
SET search_path = pg_catalog, public, pg_temp
AS $$
DECLARE
    v_remaining INTEGER;
BEGIN
    IF p_amount IS NULL OR p_amount < 1 THEN
        RAISE EXCEPTION 'credit amount must be positive';
    END IF;

    IF EXISTS (SELECT 1 FROM public.credit_charges WHERE id = p_charge_id) THEN
        SELECT credits_balance INTO v_remaining FROM public.profiles WHERE id = p_user_id;
        RETURN v_remaining;
    END IF;

    UPDATE public.profiles
    SET credits_balance = credits_balance - p_amount,
        credits_used = COALESCE(credits_used, 0) + p_amount,
        updated_at = NOW()
    WHERE id = p_user_id
      AND credits_balance >= p_amount
    RETURNING credits_balance INTO v_remaining;

    IF v_remaining IS NULL THEN
        RETURN NULL;
    END IF;

    INSERT INTO public.credit_charges (id, user_id, amount, reason, surface)
    VALUES (p_charge_id, p_user_id, p_amount, left(p_reason, 80), left(COALESCE(p_surface, 'web'), 20));

    RETURN v_remaining;
END;
$$;

-- Returns the credits refunded by this call (0 when nothing is left to refund).
-- p_amount NULL refunds whatever remains of the charge.
CREATE OR REPLACE FUNCTION public.refund_credit_charge(
    p_charge_id TEXT,
    p_amount INTEGER DEFAULT NULL
)
RETURNS INTEGER
LANGUAGE plpgsql
SECURITY DEFINER
SET search_path = pg_catalog, public, pg_temp
AS $$
DECLARE
    v_user_id UUID;
    v_left INTEGER;
    v_refund INTEGER;
BEGIN
    SELECT user_id, amount - refunded_amount INTO v_user_id, v_left
    FROM public.credit_charges
    WHERE id = p_charge_id
    FOR UPDATE;

    IF v_user_id IS NULL OR v_left <= 0 THEN
        RETURN 0;
    END IF;

    v_refund := LEAST(COALESCE(p_amount, v_left), v_left);
    IF v_refund <= 0 THEN
        RETURN 0;
    END IF;

    UPDATE public.credit_charges
    SET refunded_amount = refunded_amount + v_refund,
        refunded_at = NOW()
    WHERE id = p_charge_id;

    UPDATE public.profiles
    SET credits_balance = credits_balance + v_refund,
        credits_used = GREATEST(COALESCE(credits_used, 0) - v_refund, 0),
        updated_at = NOW()
    WHERE id = v_user_id;

    RETURN v_refund;
END;
$$;

REVOKE ALL ON FUNCTION public.charge_credits(TEXT, UUID, INTEGER, TEXT, TEXT) FROM PUBLIC, anon, authenticated;
GRANT EXECUTE ON FUNCTION public.charge_credits(TEXT, UUID, INTEGER, TEXT, TEXT) TO service_role;
REVOKE ALL ON FUNCTION public.refund_credit_charge(TEXT, INTEGER) FROM PUBLIC, anon, authenticated;
GRANT EXECUTE ON FUNCTION public.refund_credit_charge(TEXT, INTEGER) TO service_role;
