-- Optional monthly credit budget per MCP key (InsForge project). All keys draw
-- on the owner's single account balance; a budget only caps what one key may
-- spend per UTC calendar month. NULL budget = no per-key cap.

ALTER TABLE public.mcp_api_keys
    ADD COLUMN IF NOT EXISTS monthly_budget_credits INTEGER
        CHECK (monthly_budget_credits IS NULL OR monthly_budget_credits >= 0),
    ADD COLUMN IF NOT EXISTS budget_period TEXT,
    ADD COLUMN IF NOT EXISTS budget_used INTEGER NOT NULL DEFAULT 0;

CREATE OR REPLACE FUNCTION public.reserve_mcp_key_budget(
    p_key_id TEXT,
    p_amount INTEGER
)
RETURNS BOOLEAN
LANGUAGE plpgsql
SECURITY DEFINER
SET search_path = pg_catalog, public, pg_temp
AS $$
DECLARE
    v_period TEXT := to_char(NOW() AT TIME ZONE 'UTC', 'YYYY-MM');
    v_id TEXT;
BEGIN
    IF p_amount IS NULL OR p_amount < 1 THEN
        RAISE EXCEPTION 'credit amount must be positive';
    END IF;

    UPDATE public.mcp_api_keys
    SET budget_used = (CASE WHEN budget_period = v_period THEN budget_used ELSE 0 END) + p_amount,
        budget_period = v_period
    WHERE id = p_key_id
      AND revoked_at IS NULL
      AND (expires_at IS NULL OR expires_at > NOW())
      AND (
          monthly_budget_credits IS NULL
          OR (CASE WHEN budget_period = v_period THEN budget_used ELSE 0 END) + p_amount
             <= monthly_budget_credits
      )
    RETURNING id INTO v_id;

    RETURN v_id IS NOT NULL;
END;
$$;

DROP FUNCTION IF EXISTS public.release_mcp_key_budget(TEXT, INTEGER);

-- p_period is the UTC month the spend was reserved in; a refund never lowers
-- a later month's usage.
CREATE OR REPLACE FUNCTION public.release_mcp_key_budget(
    p_key_id TEXT,
    p_amount INTEGER,
    p_period TEXT DEFAULT NULL
)
RETURNS VOID
LANGUAGE plpgsql
SECURITY DEFINER
SET search_path = pg_catalog, public, pg_temp
AS $$
BEGIN
    UPDATE public.mcp_api_keys
    SET budget_used = GREATEST(budget_used - GREATEST(p_amount, 0), 0)
    WHERE id = p_key_id
      AND budget_period = COALESCE(p_period, to_char(NOW() AT TIME ZONE 'UTC', 'YYYY-MM'));
END;
$$;

-- Return refunded credits to the pre-unification MCP account they came from.
CREATE OR REPLACE FUNCTION public.refund_mcp_credit(
    p_key_id TEXT,
    p_amount INTEGER
)
RETURNS INTEGER
LANGUAGE plpgsql
SECURITY DEFINER
SET search_path = pg_catalog, public, pg_temp
AS $$
DECLARE
    v_owner_id UUID;
    v_balance INTEGER;
BEGIN
    IF p_amount IS NULL OR p_amount < 1 THEN
        RAISE EXCEPTION 'credit amount must be positive';
    END IF;

    SELECT owner_id INTO v_owner_id FROM public.mcp_api_keys WHERE id = p_key_id;
    IF v_owner_id IS NULL THEN
        RETURN NULL;
    END IF;

    UPDATE public.mcp_accounts
    SET credits_balance = credits_balance + p_amount,
        updated_at = NOW()
    WHERE owner_id = v_owner_id
    RETURNING credits_balance INTO v_balance;

    RETURN v_balance;
END;
$$;

REVOKE ALL ON FUNCTION public.reserve_mcp_key_budget(TEXT, INTEGER) FROM PUBLIC, anon, authenticated;
GRANT EXECUTE ON FUNCTION public.reserve_mcp_key_budget(TEXT, INTEGER) TO service_role;
REVOKE ALL ON FUNCTION public.release_mcp_key_budget(TEXT, INTEGER, TEXT) FROM PUBLIC, anon, authenticated;
GRANT EXECUTE ON FUNCTION public.release_mcp_key_budget(TEXT, INTEGER, TEXT) TO service_role;
REVOKE ALL ON FUNCTION public.refund_mcp_credit(TEXT, INTEGER) FROM PUBLIC, anon, authenticated;
GRANT EXECUTE ON FUNCTION public.refund_mcp_credit(TEXT, INTEGER) TO service_role;
