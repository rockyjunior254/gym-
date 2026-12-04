-- =============================================================================
-- STRAKLY GYM MANAGEMENT SYSTEM — MEMBERSHIP, PACKAGES, ENTITLEMENTS, BILLING & PAYMENTS
-- Migration: 20261130_membership_packages_entitlements_billing.sql
-- =============================================================================

-- 1. EXTENSIONS
CREATE EXTENSION IF NOT EXISTS "uuid-ossp";
CREATE EXTENSION IF NOT EXISTS "pgcrypto";

-- =============================================================================
-- 2. CENTRAL SERVICES CATALOGUE (Enhanced)
-- =============================================================================
CREATE TABLE IF NOT EXISTS public.services (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    name TEXT NOT NULL,
    slug TEXT UNIQUE,
    category TEXT NOT NULL DEFAULT 'Facility Access',
    description TEXT,
    duration_minutes INTEGER,
    price_kes NUMERIC(10, 2) DEFAULT 0.00,
    image_url TEXT,
    benefits JSONB DEFAULT '[]'::jsonb,
    booking_required BOOLEAN DEFAULT FALSE,
    max_capacity INTEGER,
    cancellation_lead_hours INTEGER DEFAULT 2,
    requires_trainer BOOLEAN DEFAULT FALSE,
    sort_order INTEGER DEFAULT 0,
    is_active BOOLEAN DEFAULT TRUE,
    is_published BOOLEAN DEFAULT TRUE,
    view_count INTEGER DEFAULT 0,
    is_archived BOOLEAN DEFAULT FALSE,
    archived_at TIMESTAMPTZ,
    created_at TIMESTAMPTZ DEFAULT NOW(),
    updated_at TIMESTAMPTZ DEFAULT NOW()
);

-- Ensure all new columns exist on public.services
DO $$
BEGIN
    ALTER TABLE public.services ADD COLUMN IF NOT EXISTS slug TEXT;
    ALTER TABLE public.services ADD COLUMN IF NOT EXISTS category TEXT DEFAULT 'Facility Access';
    ALTER TABLE public.services ADD COLUMN IF NOT EXISTS sort_order INTEGER DEFAULT 0;
    ALTER TABLE public.services ADD COLUMN IF NOT EXISTS is_published BOOLEAN DEFAULT TRUE;
    ALTER TABLE public.services ADD COLUMN IF NOT EXISTS booking_required BOOLEAN DEFAULT FALSE;
    ALTER TABLE public.services ADD COLUMN IF NOT EXISTS max_capacity INTEGER;
    ALTER TABLE public.services ADD COLUMN IF NOT EXISTS cancellation_lead_hours INTEGER DEFAULT 2;
    ALTER TABLE public.services ADD COLUMN IF NOT EXISTS requires_trainer BOOLEAN DEFAULT FALSE;
    ALTER TABLE public.services ADD COLUMN IF NOT EXISTS price_kes NUMERIC(10, 2) DEFAULT 0.00;
END $$;

-- =============================================================================
-- 3. PACKAGES AND PACKAGE VERSIONS (Immutable Versioning)
-- =============================================================================
CREATE TABLE IF NOT EXISTS public.packages (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    name TEXT NOT NULL,
    slug TEXT UNIQUE,
    description TEXT,
    category TEXT NOT NULL DEFAULT 'General',
    image_url TEXT,
    status TEXT NOT NULL DEFAULT 'published' CHECK (status IN ('draft', 'published', 'paused', 'archived')),
    promotional_label TEXT,
    admin_notes TEXT,
    sort_order INTEGER DEFAULT 0,
    created_at TIMESTAMPTZ DEFAULT NOW(),
    updated_at TIMESTAMPTZ DEFAULT NOW()
);

CREATE TABLE IF NOT EXISTS public.package_versions (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    package_id UUID NOT NULL REFERENCES public.packages(id) ON DELETE CASCADE,
    version_number INTEGER NOT NULL DEFAULT 1,
    billing_model TEXT NOT NULL CHECK (billing_model IN ('fixed_duration', 'recurring')),
    price NUMERIC(10, 2) NOT NULL CHECK (price >= 0),
    currency TEXT NOT NULL DEFAULT 'KES',
    duration_days INTEGER NOT NULL DEFAULT 30,
    duration_unit TEXT NOT NULL DEFAULT 'days' CHECK (duration_unit IN ('days', 'weeks', 'months', 'years')),
    billing_interval TEXT DEFAULT 'monthly' CHECK (billing_interval IN ('none', 'monthly', 'quarterly', 'semiannual', 'annual')),
    grace_period_days INTEGER NOT NULL DEFAULT 3,
    auto_renewal_eligible BOOLEAN DEFAULT TRUE,
    freeze_eligible BOOLEAN DEFAULT TRUE,
    max_freeze_days INTEGER DEFAULT 30,
    max_freeze_requests INTEGER DEFAULT 2,
    terms_and_conditions TEXT,
    is_active BOOLEAN DEFAULT TRUE,
    created_at TIMESTAMPTZ DEFAULT NOW(),
    UNIQUE(package_id, version_number)
);

-- Package Entitlements (Services included in a Package Version)
CREATE TABLE IF NOT EXISTS public.package_entitlements (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    package_version_id UUID NOT NULL REFERENCES public.package_versions(id) ON DELETE CASCADE,
    service_id UUID NOT NULL REFERENCES public.services(id) ON DELETE CASCADE,
    entitlement_type TEXT NOT NULL DEFAULT 'unlimited' CHECK (entitlement_type IN ('unlimited', 'quantity_based', 'time_restricted', 'schedule_restricted', 'discount_based', 'not_included')),
    quantity_allowance INTEGER, -- null = unlimited
    reset_period TEXT DEFAULT 'membership_cycle' CHECK (reset_period IN ('none', 'daily', 'weekly', 'calendar_month', 'membership_cycle', 'quarterly')),
    carry_forward BOOLEAN DEFAULT FALSE,
    allowed_start_time TIME,
    allowed_end_time TIME,
    allowed_days_of_week INTEGER[], -- 1=Monday ... 7=Sunday
    discount_percentage NUMERIC(5, 2) DEFAULT 0.00,
    created_at TIMESTAMPTZ DEFAULT NOW(),
    UNIQUE(package_version_id, service_id)
);

-- Compatibility with existing membership_plans
CREATE OR REPLACE VIEW public.membership_plans_compat AS
SELECT 
    pv.id,
    p.name,
    p.description,
    CASE 
        WHEN pv.duration_days <= 1 THEN 'daily'
        WHEN pv.duration_days <= 7 THEN 'weekly'
        WHEN pv.duration_days <= 31 THEN 'monthly'
        WHEN pv.duration_days <= 93 THEN 'quarterly'
        ELSE 'annual'
    END AS duration_type,
    pv.duration_days,
    pv.price,
    '[]'::jsonb AS benefits,
    (p.status = 'published' AND pv.is_active = TRUE) AS is_active,
    (p.promotional_label IS NOT NULL) AS is_featured,
    (p.status = 'archived') AS is_archived,
    NULL::TIMESTAMPTZ AS archived_at,
    p.sort_order,
    p.created_at,
    p.updated_at
FROM public.packages p
JOIN public.package_versions pv ON pv.package_id = p.id;

-- =============================================================================
-- 4. MEMBERSHIP MANAGEMENT & LIFECYCLE
-- =============================================================================
CREATE TABLE IF NOT EXISTS public.memberships (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    member_id UUID NOT NULL REFERENCES public.profiles(id) ON DELETE CASCADE,
    package_id UUID NOT NULL REFERENCES public.packages(id) ON DELETE RESTRICT,
    package_version_id UUID NOT NULL REFERENCES public.package_versions(id) ON DELETE RESTRICT,
    status TEXT NOT NULL DEFAULT 'pending_payment' CHECK (status IN (
        'pending_payment', 'scheduled', 'active', 'frozen', 'past_due', 'grace_period', 'expired', 'cancelled', 'terminated'
    )),
    start_date DATE,
    end_date DATE,
    next_billing_date DATE,
    billing_model TEXT NOT NULL DEFAULT 'fixed_duration',
    auto_renew BOOLEAN DEFAULT FALSE,
    renewal_count INTEGER DEFAULT 0,
    assigned_by UUID REFERENCES public.profiles(id) ON DELETE SET NULL,
    assignment_type TEXT NOT NULL DEFAULT 'self_purchase' CHECK (assignment_type IN ('self_purchase', 'admin_assignment', 'complimentary')),
    complimentary_reason TEXT,
    notes TEXT,
    cancellation_reason TEXT,
    cancelled_at TIMESTAMPTZ,
    created_at TIMESTAMPTZ DEFAULT NOW(),
    updated_at TIMESTAMPTZ DEFAULT NOW()
);

-- Membership Periods (Each active or completed cycle)
CREATE TABLE IF NOT EXISTS public.membership_periods (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    membership_id UUID NOT NULL REFERENCES public.memberships(id) ON DELETE CASCADE,
    period_number INTEGER NOT NULL DEFAULT 1,
    start_date DATE NOT NULL,
    end_date DATE NOT NULL,
    status TEXT NOT NULL DEFAULT 'active' CHECK (status IN ('active', 'completed', 'extended_freeze', 'terminated')),
    created_at TIMESTAMPTZ DEFAULT NOW()
);

-- Membership Package Changes (Upgrades/Downgrades)
CREATE TABLE IF NOT EXISTS public.membership_changes (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    membership_id UUID NOT NULL REFERENCES public.memberships(id) ON DELETE CASCADE,
    member_id UUID NOT NULL REFERENCES public.profiles(id) ON DELETE CASCADE,
    old_package_version_id UUID NOT NULL REFERENCES public.package_versions(id),
    new_package_version_id UUID NOT NULL REFERENCES public.package_versions(id),
    change_type TEXT NOT NULL CHECK (change_type IN ('upgrade', 'downgrade')),
    status TEXT NOT NULL DEFAULT 'pending' CHECK (status IN ('pending', 'approved', 'rejected', 'applied', 'cancelled')),
    effective_date DATE,
    prorated_amount NUMERIC(10, 2) DEFAULT 0.00,
    requested_by UUID NOT NULL REFERENCES public.profiles(id),
    approved_by UUID REFERENCES public.profiles(id),
    notes TEXT,
    rejection_reason TEXT,
    created_at TIMESTAMPTZ DEFAULT NOW(),
    updated_at TIMESTAMPTZ DEFAULT NOW()
);

-- Membership Freezes
CREATE TABLE IF NOT EXISTS public.membership_freezes (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    membership_id UUID NOT NULL REFERENCES public.memberships(id) ON DELETE CASCADE,
    member_id UUID NOT NULL REFERENCES public.profiles(id) ON DELETE CASCADE,
    freeze_start DATE NOT NULL,
    freeze_end DATE NOT NULL,
    days_frozen INTEGER GENERATED ALWAYS AS (freeze_end - freeze_start + 1) STORED,
    status TEXT NOT NULL DEFAULT 'pending' CHECK (status IN ('pending', 'approved', 'rejected', 'active', 'completed', 'cancelled')),
    reason TEXT NOT NULL,
    requested_by UUID NOT NULL REFERENCES public.profiles(id),
    approved_by UUID REFERENCES public.profiles(id),
    approved_at TIMESTAMPTZ,
    rejection_reason TEXT,
    original_end_date DATE,
    adjusted_end_date DATE,
    created_at TIMESTAMPTZ DEFAULT NOW(),
    updated_at TIMESTAMPTZ DEFAULT NOW()
);

-- =============================================================================
-- 5. BILLING, INVOICING & PAYMENT ARCHITECTURE
-- =============================================================================
CREATE TABLE IF NOT EXISTS public.invoices (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    invoice_number TEXT UNIQUE NOT NULL,
    member_id UUID NOT NULL REFERENCES public.profiles(id) ON DELETE CASCADE,
    membership_id UUID REFERENCES public.memberships(id) ON DELETE SET NULL,
    item_type TEXT NOT NULL DEFAULT 'membership' CHECK (item_type IN ('membership', 'renewal', 'upgrade', 'addon', 'store_order', 'service_fee')),
    subtotal NUMERIC(10, 2) NOT NULL CHECK (subtotal >= 0),
    discount_amount NUMERIC(10, 2) NOT NULL DEFAULT 0.00 CHECK (discount_amount >= 0),
    tax_amount NUMERIC(10, 2) NOT NULL DEFAULT 0.00,
    total_amount NUMERIC(10, 2) NOT NULL CHECK (total_amount >= 0),
    amount_paid NUMERIC(10, 2) NOT NULL DEFAULT 0.00 CHECK (amount_paid >= 0),
    currency TEXT NOT NULL DEFAULT 'KES',
    status TEXT NOT NULL DEFAULT 'open' CHECK (status IN ('draft', 'open', 'partially_paid', 'paid', 'overdue', 'void')),
    due_date DATE,
    paid_at TIMESTAMPTZ,
    notes TEXT,
    created_at TIMESTAMPTZ DEFAULT NOW(),
    updated_at TIMESTAMPTZ DEFAULT NOW()
);

CREATE TABLE IF NOT EXISTS public.invoice_items (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    invoice_id UUID NOT NULL REFERENCES public.invoices(id) ON DELETE CASCADE,
    description TEXT NOT NULL,
    quantity INTEGER NOT NULL DEFAULT 1 CHECK (quantity > 0),
    unit_price NUMERIC(10, 2) NOT NULL CHECK (unit_price >= 0),
    total_price NUMERIC(10, 2) NOT NULL CHECK (total_price >= 0),
    service_id UUID REFERENCES public.services(id) ON DELETE SET NULL,
    package_version_id UUID REFERENCES public.package_versions(id) ON DELETE SET NULL,
    created_at TIMESTAMPTZ DEFAULT NOW()
);

-- Billing Payments (Cash and M-Pesa tracking — separate from public.payments compatibility view)
CREATE TABLE IF NOT EXISTS public.billing_payments (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    receipt_number TEXT UNIQUE NOT NULL,
    invoice_id UUID REFERENCES public.invoices(id) ON DELETE SET NULL,
    member_id UUID REFERENCES public.profiles(id) ON DELETE SET NULL,
    subscription_id UUID REFERENCES public.member_subscriptions(id) ON DELETE SET NULL,
    amount NUMERIC(10, 2) NOT NULL CHECK (amount > 0),
    currency TEXT NOT NULL DEFAULT 'KES',
    payment_method TEXT NOT NULL CHECK (payment_method IN ('CASH', 'MPESA')),
    status TEXT NOT NULL DEFAULT 'pending' CHECK (status IN ('pending', 'initiated', 'confirmed', 'failed', 'cancelled', 'reversed', 'refunded')),
    payment_date TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    recorded_by UUID REFERENCES public.profiles(id) ON DELETE SET NULL,
    notes TEXT,
    correction_reason TEXT,
    reversed_at TIMESTAMPTZ,
    reversed_by UUID REFERENCES public.profiles(id) ON DELETE SET NULL,
    created_at TIMESTAMPTZ DEFAULT NOW(),
    updated_at TIMESTAMPTZ DEFAULT NOW()
);

-- Physical Cash Collection Records (Detailed receipt verification)
CREATE TABLE IF NOT EXISTS public.cash_collection_records (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    payment_id UUID NOT NULL REFERENCES public.billing_payments(id) ON DELETE CASCADE,
    invoice_id UUID NOT NULL REFERENCES public.invoices(id) ON DELETE CASCADE,
    collected_amount NUMERIC(10, 2) NOT NULL,
    received_by UUID NOT NULL REFERENCES public.profiles(id),
    receipt_issued_number TEXT NOT NULL,
    notes TEXT,
    collected_at TIMESTAMPTZ DEFAULT NOW()
);

-- M-Pesa Provider Transactions (Prepared for Swifta STK Push Integration)
CREATE TABLE IF NOT EXISTS public.mpesa_transactions (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    payment_id UUID REFERENCES public.billing_payments(id) ON DELETE SET NULL,
    invoice_id UUID REFERENCES public.invoices(id) ON DELETE SET NULL,
    member_id UUID REFERENCES public.profiles(id) ON DELETE SET NULL,
    phone_number TEXT NOT NULL,
    amount NUMERIC(10, 2) NOT NULL,
    provider_name TEXT NOT NULL DEFAULT 'swifta',
    checkout_request_id TEXT UNIQUE,
    merchant_request_id TEXT,
    mpesa_receipt_number TEXT,
    status TEXT NOT NULL DEFAULT 'initiated' CHECK (status IN ('initiated', 'pending', 'successful', 'failed', 'cancelled', 'timeout')),
    result_code TEXT,
    result_desc TEXT,
    request_payload JSONB,
    response_payload JSONB,
    callback_payload JSONB,
    created_at TIMESTAMPTZ DEFAULT NOW(),
    updated_at TIMESTAMPTZ DEFAULT NOW()
);

-- =============================================================================
-- 6. ADD-ON PRODUCTS & SERVICES
-- =============================================================================
CREATE TABLE IF NOT EXISTS public.addon_products (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    name TEXT NOT NULL,
    description TEXT,
    service_id UUID NOT NULL REFERENCES public.services(id) ON DELETE RESTRICT,
    price NUMERIC(10, 2) NOT NULL CHECK (price >= 0),
    currency TEXT NOT NULL DEFAULT 'KES',
    quantity INTEGER NOT NULL DEFAULT 1 CHECK (quantity > 0),
    validity_days INTEGER NOT NULL DEFAULT 30,
    billing_type TEXT NOT NULL DEFAULT 'one_time' CHECK (billing_type IN ('one_time', 'recurring')),
    unlocks_service BOOLEAN DEFAULT TRUE,
    is_active BOOLEAN DEFAULT TRUE,
    sort_order INTEGER DEFAULT 0,
    created_at TIMESTAMPTZ DEFAULT NOW(),
    updated_at TIMESTAMPTZ DEFAULT NOW()
);

CREATE TABLE IF NOT EXISTS public.membership_addons (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    addon_id UUID NOT NULL REFERENCES public.addon_products(id) ON DELETE RESTRICT,
    member_id UUID NOT NULL REFERENCES public.profiles(id) ON DELETE CASCADE,
    membership_id UUID REFERENCES public.memberships(id) ON DELETE SET NULL,
    invoice_id UUID REFERENCES public.invoices(id) ON DELETE SET NULL,
    quantity_granted INTEGER NOT NULL,
    quantity_remaining INTEGER NOT NULL,
    status TEXT NOT NULL DEFAULT 'pending_payment' CHECK (status IN ('pending_payment', 'active', 'consumed', 'expired', 'cancelled')),
    valid_from TIMESTAMPTZ,
    valid_until TIMESTAMPTZ,
    created_at TIMESTAMPTZ DEFAULT NOW(),
    updated_at TIMESTAMPTZ DEFAULT NOW()
);

-- =============================================================================
-- 7. AUDITABLE ENTITLEMENT LEDGER & SERVICE USAGE
-- =============================================================================
CREATE TABLE IF NOT EXISTS public.entitlement_grants (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    member_id UUID NOT NULL REFERENCES public.profiles(id) ON DELETE CASCADE,
    membership_id UUID REFERENCES public.memberships(id) ON DELETE CASCADE,
    membership_addon_id UUID REFERENCES public.membership_addons(id) ON DELETE CASCADE,
    service_id UUID NOT NULL REFERENCES public.services(id) ON DELETE RESTRICT,
    grant_type TEXT NOT NULL CHECK (grant_type IN ('unlimited', 'quantity_based', 'addon')),
    initial_quantity INTEGER,
    remaining_quantity INTEGER,
    reserved_quantity INTEGER NOT NULL DEFAULT 0,
    valid_from TIMESTAMPTZ NOT NULL,
    valid_until TIMESTAMPTZ NOT NULL,
    reset_cycle_date DATE,
    status TEXT NOT NULL DEFAULT 'active' CHECK (status IN ('active', 'exhausted', 'expired', 'frozen', 'cancelled')),
    created_at TIMESTAMPTZ DEFAULT NOW(),
    updated_at TIMESTAMPTZ DEFAULT NOW()
);

CREATE TABLE IF NOT EXISTS public.entitlement_ledger (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    grant_id UUID REFERENCES public.entitlement_grants(id) ON DELETE SET NULL,
    member_id UUID NOT NULL REFERENCES public.profiles(id) ON DELETE CASCADE,
    service_id UUID NOT NULL REFERENCES public.services(id) ON DELETE RESTRICT,
    operation TEXT NOT NULL CHECK (operation IN (
        'grant', 'reservation', 'consumption', 'reservation_release', 'expiration', 'carry_forward', 'admin_adjustment', 'reversal'
    )),
    quantity INTEGER NOT NULL,
    balance_after INTEGER,
    reference_id TEXT, -- e.g. booking ID, attendance ID, invoice ID
    performed_by UUID REFERENCES public.profiles(id) ON DELETE SET NULL,
    reason TEXT,
    created_at TIMESTAMPTZ DEFAULT NOW()
);

-- Service Bookings (Entitlement-guarded bookings)
CREATE TABLE IF NOT EXISTS public.service_bookings (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    booking_number TEXT UNIQUE NOT NULL,
    member_id UUID NOT NULL REFERENCES public.profiles(id) ON DELETE CASCADE,
    service_id UUID NOT NULL REFERENCES public.services(id) ON DELETE RESTRICT,
    trainer_id UUID REFERENCES public.profiles(id) ON DELETE SET NULL,
    booking_date DATE NOT NULL,
    start_time TIME NOT NULL,
    end_time TIME,
    status TEXT NOT NULL DEFAULT 'confirmed' CHECK (status IN ('confirmed', 'completed', 'cancelled', 'no_show')),
    entitlement_grant_id UUID REFERENCES public.entitlement_grants(id) ON DELETE SET NULL,
    notes TEXT,
    completed_at TIMESTAMPTZ,
    completed_by UUID REFERENCES public.profiles(id) ON DELETE SET NULL,
    created_at TIMESTAMPTZ DEFAULT NOW(),
    updated_at TIMESTAMPTZ DEFAULT NOW()
);

-- =============================================================================
-- 8. INDEXES FOR HIGH-THROUGHPUT PERFORMANCE
-- =============================================================================
CREATE INDEX IF NOT EXISTS idx_memberships_member_status ON public.memberships(member_id, status);
CREATE INDEX IF NOT EXISTS idx_invoices_member_status ON public.invoices(member_id, status);
CREATE INDEX IF NOT EXISTS idx_billing_payments_invoice ON public.billing_payments(invoice_id);
CREATE INDEX IF NOT EXISTS idx_entitlement_grants_member_service ON public.entitlement_grants(member_id, service_id, status);
CREATE INDEX IF NOT EXISTS idx_entitlement_ledger_grant ON public.entitlement_ledger(grant_id, created_at DESC);
CREATE INDEX IF NOT EXISTS idx_service_bookings_member_date ON public.service_bookings(member_id, booking_date);
CREATE INDEX IF NOT EXISTS idx_service_bookings_trainer_date ON public.service_bookings(trainer_id, booking_date);
