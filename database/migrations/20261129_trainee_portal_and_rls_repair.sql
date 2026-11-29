-- =============================================================================
-- STRAKLY GYM MANAGEMENT SYSTEM: RLS POLICIES & SCHEMA REPAIR MIGRATION
-- File: 20261129_trainee_portal_and_rls_repair.sql
-- Description:
--   1. Ensures RLS policies on equipment_reservations, service_inquiries, and store_orders
--      allow authenticated trainees to SELECT and INSERT their own records.
--   2. Enables administrative oversight for admins and trainers.
--   3. Guarantees safe and idempotent policy definitions without disabling RLS.
-- =============================================================================

DO $$
BEGIN
    -- -------------------------------------------------------------------------
    -- 1. EQUIPMENT RESERVATIONS RLS POLICIES
    -- -------------------------------------------------------------------------
    ALTER TABLE IF EXISTS public.equipment_reservations ENABLE ROW LEVEL SECURITY;

    -- Drop existing conflicting policies
    DROP POLICY IF EXISTS "Members can view own equipment reservations" ON public.equipment_reservations;
    DROP POLICY IF EXISTS "Members can reserve equipment" ON public.equipment_reservations;
    DROP POLICY IF EXISTS "Admins full management of equipment reservations" ON public.equipment_reservations;
    DROP POLICY IF EXISTS "Trainers view equipment reservations" ON public.equipment_reservations;

    -- Authenticated members view their own reservations; admins and trainers can view all
    CREATE POLICY "Members can view own equipment reservations"
        ON public.equipment_reservations FOR SELECT
        USING (
            member_id = auth.uid() 
            OR EXISTS (
                SELECT 1 FROM public.profiles 
                WHERE profiles.id = auth.uid() AND profiles.role IN ('admin', 'trainer')
            )
        );

    -- Authenticated members can only reserve equipment for their own account
    CREATE POLICY "Members can reserve equipment"
        ON public.equipment_reservations FOR INSERT
        WITH CHECK (
            member_id = auth.uid() 
            OR EXISTS (
                SELECT 1 FROM public.profiles 
                WHERE profiles.id = auth.uid() AND profiles.role = 'admin'
            )
        );

    -- Members can cancel their own active reservations; admins can manage all
    CREATE POLICY "Members can update own active reservations"
        ON public.equipment_reservations FOR UPDATE
        USING (
            member_id = auth.uid() 
            OR EXISTS (
                SELECT 1 FROM public.profiles 
                WHERE profiles.id = auth.uid() AND profiles.role = 'admin'
            )
        )
        WITH CHECK (
            member_id = auth.uid() 
            OR EXISTS (
                SELECT 1 FROM public.profiles 
                WHERE profiles.id = auth.uid() AND profiles.role = 'admin'
            )
        );

    -- -------------------------------------------------------------------------
    -- 2. SERVICE INQUIRIES RLS POLICIES
    -- -------------------------------------------------------------------------
    ALTER TABLE IF EXISTS public.service_inquiries ENABLE ROW LEVEL SECURITY;

    DROP POLICY IF EXISTS "Members can view own service inquiries" ON public.service_inquiries;
    DROP POLICY IF EXISTS "Members can submit service inquiries" ON public.service_inquiries;
    DROP POLICY IF EXISTS "Admins manage service inquiries" ON public.service_inquiries;

    -- Members view their own inquiries; admins can view all inquiries
    CREATE POLICY "Members can view own service inquiries"
        ON public.service_inquiries FOR SELECT
        USING (
            member_id = auth.uid() 
            OR EXISTS (
                SELECT 1 FROM public.profiles 
                WHERE profiles.id = auth.uid() AND profiles.role IN ('admin', 'trainer')
            )
        );

    -- Members insert inquiries belonging strictly to their authenticated account
    CREATE POLICY "Members can submit service inquiries"
        ON public.service_inquiries FOR INSERT
        WITH CHECK (
            member_id = auth.uid() 
            OR EXISTS (
                SELECT 1 FROM public.profiles 
                WHERE profiles.id = auth.uid() AND profiles.role = 'admin'
            )
        );

    -- Admins manage and update inquiries (e.g. status changes, admin notes)
    CREATE POLICY "Admins manage service inquiries"
        ON public.service_inquiries FOR UPDATE
        USING (
            EXISTS (
                SELECT 1 FROM public.profiles 
                WHERE profiles.id = auth.uid() AND profiles.role = 'admin'
            )
        );

    -- -------------------------------------------------------------------------
    -- 3. STORE ORDERS RLS POLICIES
    -- -------------------------------------------------------------------------
    ALTER TABLE IF EXISTS public.store_orders ENABLE ROW LEVEL SECURITY;

    DROP POLICY IF EXISTS "Members can view own store orders" ON public.store_orders;
    DROP POLICY IF EXISTS "Members can place store orders" ON public.store_orders;
    DROP POLICY IF EXISTS "Admins manage store orders" ON public.store_orders;

    CREATE POLICY "Members can view own store orders"
        ON public.store_orders FOR SELECT
        USING (
            member_id = auth.uid() 
            OR EXISTS (
                SELECT 1 FROM public.profiles 
                WHERE profiles.id = auth.uid() AND profiles.role = 'admin'
            )
        );

    CREATE POLICY "Members can place store orders"
        ON public.store_orders FOR INSERT
        WITH CHECK (
            member_id = auth.uid() 
            OR EXISTS (
                SELECT 1 FROM public.profiles 
                WHERE profiles.id = auth.uid() AND profiles.role = 'admin'
            )
        );

    CREATE POLICY "Admins manage store orders"
        ON public.store_orders FOR UPDATE
        USING (
            EXISTS (
                SELECT 1 FROM public.profiles 
                WHERE profiles.id = auth.uid() AND profiles.role = 'admin'
            )
        );

    -- -------------------------------------------------------------------------
    -- 4. TABLE GRANTS FOR AUTHENTICATED USERS
    -- -------------------------------------------------------------------------
    GRANT SELECT, INSERT, UPDATE ON public.equipment_reservations TO authenticated;
    GRANT SELECT, INSERT, UPDATE ON public.service_inquiries TO authenticated;
    GRANT SELECT, INSERT, UPDATE ON public.store_orders TO authenticated;
    GRANT SELECT ON public.store_products TO authenticated, anon;
    GRANT SELECT ON public.gym_equipment TO authenticated, anon;
    GRANT SELECT ON public.services TO authenticated, anon;

END $$;
