-- =============================================================================
-- DONN'S FITNESS — SWIFTA M-PESA PAYMENTS MIGRATION (IDEMPOTENT)
-- File: database/migrations/20261204_swifta_mpesa_payments.sql
-- Purpose: Ensures standalone mpesa_transactions tracking for Memberships,
--          Subscriptions, Renewals, Upgrades, Pro Shop Orders, and Services.
-- =============================================================================

CREATE EXTENSION IF NOT EXISTS "pgcrypto";

CREATE TABLE IF NOT EXISTS public.mpesa_transactions (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    member_id UUID REFERENCES public.profiles(id) ON DELETE SET NULL,
    subscription_id UUID REFERENCES public.member_subscriptions(id) ON DELETE SET NULL,
    store_order_id UUID REFERENCES public.store_orders(id) ON DELETE SET NULL,
    service_id UUID REFERENCES public.services(id) ON DELETE SET NULL,
    reference_type TEXT NOT NULL DEFAULT 'membership'
        CHECK (reference_type IN ('membership', 'subscription', 'renewal', 'upgrade', 'store_order', 'service', 'addon', 'invoice')),
    reference_id TEXT,
    account_reference TEXT NOT NULL,
    description TEXT,
    phone_number TEXT NOT NULL,
    amount NUMERIC(10, 2) NOT NULL CHECK (amount > 0),
    currency TEXT NOT NULL DEFAULT 'KES',
    payment_method TEXT NOT NULL DEFAULT 'MPESA',
    provider_name TEXT NOT NULL DEFAULT 'swifta',
    app_id TEXT,
    swifta_transaction_id TEXT,
    checkout_request_id TEXT UNIQUE,
    merchant_request_id TEXT,
    mpesa_receipt_number TEXT,
    status TEXT NOT NULL DEFAULT 'initiated'
        CHECK (status IN ('initiated', 'pending', 'successful', 'failed', 'cancelled', 'timeout')),
    result_code TEXT,
    result_desc TEXT,
    reconciled BOOLEAN NOT NULL DEFAULT FALSE,
    request_payload JSONB,
    response_payload JSONB,
    callback_payload JSONB,
    initiated_at TIMESTAMPTZ DEFAULT NOW(),
    confirmed_at TIMESTAMPTZ,
    created_at TIMESTAMPTZ DEFAULT NOW(),
    updated_at TIMESTAMPTZ DEFAULT NOW()
);

-- If mpesa_transactions pre-existed from 20261130 migration, add missing columns safely
DO $$
BEGIN
    ALTER TABLE public.mpesa_transactions ADD COLUMN IF NOT EXISTS subscription_id UUID REFERENCES public.member_subscriptions(id) ON DELETE SET NULL;
    ALTER TABLE public.mpesa_transactions ADD COLUMN IF NOT EXISTS store_order_id UUID REFERENCES public.store_orders(id) ON DELETE SET NULL;
    ALTER TABLE public.mpesa_transactions ADD COLUMN IF NOT EXISTS service_id UUID REFERENCES public.services(id) ON DELETE SET NULL;
    ALTER TABLE public.mpesa_transactions ADD COLUMN IF NOT EXISTS reference_type TEXT DEFAULT 'membership';
    ALTER TABLE public.mpesa_transactions ADD COLUMN IF NOT EXISTS reference_id TEXT;
    ALTER TABLE public.mpesa_transactions ADD COLUMN IF NOT EXISTS account_reference TEXT;
    ALTER TABLE public.mpesa_transactions ADD COLUMN IF NOT EXISTS description TEXT;
    ALTER TABLE public.mpesa_transactions ADD COLUMN IF NOT EXISTS currency TEXT DEFAULT 'KES';
    ALTER TABLE public.mpesa_transactions ADD COLUMN IF NOT EXISTS payment_method TEXT DEFAULT 'MPESA';
    ALTER TABLE public.mpesa_transactions ADD COLUMN IF NOT EXISTS app_id TEXT;
    ALTER TABLE public.mpesa_transactions ADD COLUMN IF NOT EXISTS swifta_transaction_id TEXT;
    ALTER TABLE public.mpesa_transactions ADD COLUMN IF NOT EXISTS reconciled BOOLEAN DEFAULT FALSE;
    ALTER TABLE public.mpesa_transactions ADD COLUMN IF NOT EXISTS initiated_at TIMESTAMPTZ DEFAULT NOW();
    ALTER TABLE public.mpesa_transactions ADD COLUMN IF NOT EXISTS confirmed_at TIMESTAMPTZ;
END $$;

CREATE INDEX IF NOT EXISTS idx_mpesa_tx_member ON public.mpesa_transactions(member_id, created_at DESC);
CREATE INDEX IF NOT EXISTS idx_mpesa_tx_checkout ON public.mpesa_transactions(checkout_request_id);
CREATE INDEX IF NOT EXISTS idx_mpesa_tx_status ON public.mpesa_transactions(status, created_at DESC);
CREATE INDEX IF NOT EXISTS idx_mpesa_tx_ref ON public.mpesa_transactions(reference_type, reference_id);
