-- =============================================================================
-- STRAKLY GYM MANAGEMENT SYSTEM: MASTER MIGRATION
-- File: 20261129_strakly_user_reservations_attendance.sql
-- Date: 2026-11-29
-- Description:
--   1. Data retention safety: nullifies foreign keys on historical records
--      (cash_payments, attendance, store_orders, equipment_reservations, audit_logs)
--      and adds snapshot columns to prevent loss of financial and audit history.
--   2. Pro Shop Reservations & Orders: adds payment_status, collection_status,
--      expires_at, paid_at, collected_at, and front-desk tracking.
--   3. Equipment Reservations: adds reference_number, approval_status, 
--      approved_by, issued_at, issued_by, due_at (72-hour borrowing lifecycle),
--      return_condition, and return tracking.
--   4. Attendance Management: adds check_out_time, checked_out_by, duration_minutes,
--      attendance_status, and audit correction fields.
--   5. Notifications: broadens notification types for Pro Shop and Equipment events.
--   6. Configurable Platform Settings: seeds default 48-hour Pro Shop expiry.
--   7. RLS Policies and Performance Indexes.
-- =============================================================================

DO $$
BEGIN
    -- -------------------------------------------------------------------------
    -- 1. DATA RETENTION & FOREIGN KEY SAFETY
    -- -------------------------------------------------------------------------
    -- Ensure financial receipts survive member deletion by dropping NOT NULL constraints
    IF EXISTS (SELECT 1 FROM information_schema.columns WHERE table_name = 'cash_payments' AND column_name = 'member_id') THEN
        ALTER TABLE public.cash_payments ALTER COLUMN member_id DROP NOT NULL;
    END IF;
    IF EXISTS (SELECT 1 FROM information_schema.columns WHERE table_name = 'cash_payments' AND column_name = 'recorded_by') THEN
        ALTER TABLE public.cash_payments ALTER COLUMN recorded_by DROP NOT NULL;
    END IF;
    IF EXISTS (SELECT 1 FROM information_schema.columns WHERE table_name = 'cash_payments' AND column_name = 'reversed_by') THEN
        ALTER TABLE public.cash_payments ALTER COLUMN reversed_by DROP NOT NULL;
    END IF;

    -- Add snapshot columns to cash_payments if missing
    ALTER TABLE IF EXISTS public.cash_payments 
        ADD COLUMN IF NOT EXISTS member_name_snapshot VARCHAR(150),
        ADD COLUMN IF NOT EXISTS member_email_snapshot VARCHAR(150);

    -- Ensure attendance records survive member deletion
    -- manual_attendance (Base Table)
    IF EXISTS (SELECT 1 FROM pg_class c JOIN pg_namespace n ON n.oid = c.relnamespace WHERE n.nspname = 'public' AND c.relname = 'manual_attendance' AND c.relkind = 'r') THEN
        ALTER TABLE public.manual_attendance ALTER COLUMN member_id DROP NOT NULL;
        ALTER TABLE public.manual_attendance ALTER COLUMN recorded_by DROP NOT NULL;
        ALTER TABLE public.manual_attendance 
            ADD COLUMN IF NOT EXISTS member_name_snapshot VARCHAR(150),
            ADD COLUMN IF NOT EXISTS member_email_snapshot VARCHAR(150);
    END IF;

    -- attendance (Only if ordinary table; views cannot have DROP NOT NULL or ADD COLUMN)
    IF EXISTS (SELECT 1 FROM pg_class c JOIN pg_namespace n ON n.oid = c.relnamespace WHERE n.nspname = 'public' AND c.relname = 'attendance' AND c.relkind = 'r') THEN
        ALTER TABLE public.attendance ALTER COLUMN member_id DROP NOT NULL;
        ALTER TABLE public.attendance ALTER COLUMN recorded_by DROP NOT NULL;
        ALTER TABLE public.attendance 
            ADD COLUMN IF NOT EXISTS member_name_snapshot VARCHAR(150),
            ADD COLUMN IF NOT EXISTS member_email_snapshot VARCHAR(150);
    END IF;

    -- Ensure audit_logs survive user deletion
    IF EXISTS (SELECT 1 FROM information_schema.columns WHERE table_name = 'audit_logs' AND column_name = 'actor_id') THEN
        ALTER TABLE public.audit_logs ALTER COLUMN actor_id DROP NOT NULL;
    END IF;

    -- -------------------------------------------------------------------------
    -- 2. PRO SHOP STORE ORDERS & RESERVATIONS ENHANCEMENT
    -- -------------------------------------------------------------------------
    IF EXISTS (SELECT 1 FROM information_schema.tables WHERE table_name = 'store_orders') THEN
        -- Allow member_id to be nullable on store_orders for data retention
        ALTER TABLE public.store_orders ALTER COLUMN member_id DROP NOT NULL;

        -- Add full lifecycle tracking columns
        ALTER TABLE public.store_orders
            ADD COLUMN IF NOT EXISTS customer_name_snapshot VARCHAR(150),
            ADD COLUMN IF NOT EXISTS customer_email_snapshot VARCHAR(150),
            ADD COLUMN IF NOT EXISTS payment_status VARCHAR(30) DEFAULT 'unpaid',
            ADD COLUMN IF NOT EXISTS collection_status VARCHAR(30) DEFAULT 'uncollected',
            ADD COLUMN IF NOT EXISTS expires_at TIMESTAMPTZ,
            ADD COLUMN IF NOT EXISTS paid_at TIMESTAMPTZ,
            ADD COLUMN IF NOT EXISTS payment_method_detail VARCHAR(50) DEFAULT 'cash',
            ADD COLUMN IF NOT EXISTS payment_reference VARCHAR(100),
            ADD COLUMN IF NOT EXISTS payment_recorded_by UUID REFERENCES public.profiles(id) ON DELETE SET NULL,
            ADD COLUMN IF NOT EXISTS collected_at TIMESTAMPTZ,
            ADD COLUMN IF NOT EXISTS collected_by UUID REFERENCES public.profiles(id) ON DELETE SET NULL,
            ADD COLUMN IF NOT EXISTS cancellation_reason TEXT,
            ADD COLUMN IF NOT EXISTS cancelled_at TIMESTAMPTZ,
            ADD COLUMN IF NOT EXISTS cancelled_by UUID REFERENCES public.profiles(id) ON DELETE SET NULL;

        -- Populate customer snapshot for existing records
        UPDATE public.store_orders so
        SET 
            customer_name_snapshot = p.full_name,
            customer_email_snapshot = p.email
        FROM public.profiles p
        WHERE so.member_id = p.id AND so.customer_name_snapshot IS NULL;

        -- Populate default expires_at (created_at + 48h) for pending reservations where missing
        UPDATE public.store_orders
        SET expires_at = created_at + INTERVAL '48 hours'
        WHERE expires_at IS NULL;

        -- Synchronize payment and collection statuses from legacy status
        UPDATE public.store_orders
        SET 
            payment_status = CASE 
                WHEN status = 'completed' THEN 'paid' 
                WHEN status = 'cancelled' THEN 'cancelled'
                ELSE 'unpaid' 
            END,
            collection_status = CASE 
                WHEN status = 'completed' THEN 'collected' 
                WHEN status = 'ready_for_pickup' THEN 'ready'
                WHEN status = 'cancelled' THEN 'cancelled'
                ELSE 'uncollected' 
            END
        WHERE payment_status IS NULL OR payment_status = 'unpaid';
    END IF;

    -- -------------------------------------------------------------------------
    -- 3. EQUIPMENT RESERVATIONS ENHANCEMENT (72-HOUR WORKFLOW)
    -- -------------------------------------------------------------------------
    IF EXISTS (SELECT 1 FROM information_schema.tables WHERE table_name = 'equipment_reservations') THEN
        ALTER TABLE public.equipment_reservations ALTER COLUMN member_id DROP NOT NULL;

        ALTER TABLE public.equipment_reservations
            ADD COLUMN IF NOT EXISTS reference_number VARCHAR(40),
            ADD COLUMN IF NOT EXISTS member_name_snapshot VARCHAR(150),
            ADD COLUMN IF NOT EXISTS member_email_snapshot VARCHAR(150),
            ADD COLUMN IF NOT EXISTS approval_status VARCHAR(30) DEFAULT 'pending',
            ADD COLUMN IF NOT EXISTS approved_by UUID REFERENCES public.profiles(id) ON DELETE SET NULL,
            ADD COLUMN IF NOT EXISTS approved_at TIMESTAMPTZ,
            ADD COLUMN IF NOT EXISTS rejected_by UUID REFERENCES public.profiles(id) ON DELETE SET NULL,
            ADD COLUMN IF NOT EXISTS rejected_at TIMESTAMPTZ,
            ADD COLUMN IF NOT EXISTS rejection_reason TEXT,
            ADD COLUMN IF NOT EXISTS issued_at TIMESTAMPTZ,
            ADD COLUMN IF NOT EXISTS issued_by UUID REFERENCES public.profiles(id) ON DELETE SET NULL,
            ADD COLUMN IF NOT EXISTS due_at TIMESTAMPTZ,
            ADD COLUMN IF NOT EXISTS returned_by_admin UUID REFERENCES public.profiles(id) ON DELETE SET NULL,
            ADD COLUMN IF NOT EXISTS return_condition VARCHAR(50) DEFAULT 'good',
            ADD COLUMN IF NOT EXISTS return_notes TEXT;

        -- Populate reference_number for legacy rows
        UPDATE public.equipment_reservations
        SET reference_number = 'EQR-' || UPPER(SUBSTRING(REPLACE(id::text, '-', ''), 1, 8))
        WHERE reference_number IS NULL;

        -- Populate member snapshot
        UPDATE public.equipment_reservations er
        SET 
            member_name_snapshot = p.full_name,
            member_email_snapshot = p.email
        FROM public.profiles p
        WHERE er.member_id = p.id AND er.member_name_snapshot IS NULL;
    END IF;

    -- -------------------------------------------------------------------------
    -- 4. ATTENDANCE MANAGEMENT (CHECK-IN & CHECK-OUT LIFECYCLE)
    -- -------------------------------------------------------------------------
    -- 4.1 Base Table: manual_attendance (where actual physical rows are stored)
    IF EXISTS (SELECT 1 FROM pg_class c JOIN pg_namespace n ON n.oid = c.relnamespace WHERE n.nspname = 'public' AND c.relname = 'manual_attendance' AND c.relkind = 'r') THEN
        ALTER TABLE public.manual_attendance
            ADD COLUMN IF NOT EXISTS check_out_time TIMESTAMPTZ,
            ADD COLUMN IF NOT EXISTS checked_out_by UUID REFERENCES public.profiles(id) ON DELETE SET NULL,
            ADD COLUMN IF NOT EXISTS duration_minutes INT,
            ADD COLUMN IF NOT EXISTS attendance_status VARCHAR(30) DEFAULT 'present',
            ADD COLUMN IF NOT EXISTS correction_reason TEXT,
            ADD COLUMN IF NOT EXISTS corrected_by UUID REFERENCES public.profiles(id) ON DELETE SET NULL;

        UPDATE public.manual_attendance
        SET attendance_status = CASE 
            WHEN check_out_time IS NOT NULL THEN 'completed'
            ELSE 'present'
        END
        WHERE attendance_status IS NULL;
    END IF;

    -- 4.2 Relation: attendance (Handles both view or physical table configurations)
    IF EXISTS (SELECT 1 FROM pg_class c JOIN pg_namespace n ON n.oid = c.relnamespace WHERE n.nspname = 'public' AND c.relname = 'attendance' AND c.relkind = 'r') THEN
        -- If attendance is a base table
        ALTER TABLE public.attendance
            ADD COLUMN IF NOT EXISTS check_out_time TIMESTAMPTZ,
            ADD COLUMN IF NOT EXISTS checked_out_by UUID REFERENCES public.profiles(id) ON DELETE SET NULL,
            ADD COLUMN IF NOT EXISTS duration_minutes INT,
            ADD COLUMN IF NOT EXISTS attendance_status VARCHAR(30) DEFAULT 'present',
            ADD COLUMN IF NOT EXISTS correction_reason TEXT,
            ADD COLUMN IF NOT EXISTS corrected_by UUID REFERENCES public.profiles(id) ON DELETE SET NULL;

        UPDATE public.attendance
        SET attendance_status = CASE 
            WHEN check_out_time IS NOT NULL THEN 'completed'
            ELSE 'present'
        END
        WHERE attendance_status IS NULL;
    ELSIF EXISTS (SELECT 1 FROM pg_class c JOIN pg_namespace n ON n.oid = c.relnamespace WHERE n.nspname = 'public' AND c.relname = 'attendance' AND c.relkind = 'v') THEN
        -- If attendance is a VIEW over manual_attendance, drop and recreate it cleanly
        -- (PostgreSQL does not allow CREATE OR REPLACE VIEW to rename or reorder existing columns)
        DROP VIEW IF EXISTS public.attendance CASCADE;
        CREATE VIEW public.attendance AS 
        SELECT 
            id,
            member_id,
            subscription_id,
            check_in_time,
            check_out_time,
            checked_out_by,
            duration_minutes,
            attendance_status,
            recorded_by,
            status,
            notes,
            correction_reason,
            corrected_by,
            member_name_snapshot,
            member_email_snapshot,
            created_at
        FROM public.manual_attendance;
    END IF;

    -- -------------------------------------------------------------------------
    -- 5. NOTIFICATIONS TABLE ENHANCEMENTS
    -- -------------------------------------------------------------------------
    IF EXISTS (SELECT 1 FROM information_schema.tables WHERE table_schema = 'public' AND table_name = 'notifications') THEN
        ALTER TABLE public.notifications
            ADD COLUMN IF NOT EXISTS link_url TEXT,
            ADD COLUMN IF NOT EXISTS action_url TEXT;

        -- Drop existing type check constraint if present so all rich notification types are accepted
        ALTER TABLE public.notifications DROP CONSTRAINT IF EXISTS notifications_type_check;
        ALTER TABLE public.notifications ADD CONSTRAINT notifications_type_check CHECK (
            type IN (
                'general', 'membership', 'payment', 'attendance', 'workout', 
                'booking', 'announcement', 'community', 'system', 'class',
                'pro_shop', 'pro_shop_reservation', 'pro_shop_payment', 'pro_shop_collection',
                'equipment', 'equipment_reservation', 'equipment_approval', 'equipment_rejection',
                'equipment_issued', 'equipment_return', 'equipment_overdue'
            )
        );
    END IF;

    -- -------------------------------------------------------------------------
    -- 6. SYSTEM SETTINGS SEEDING
    -- -------------------------------------------------------------------------
    IF EXISTS (SELECT 1 FROM information_schema.tables WHERE table_schema = 'public' AND table_name = 'platform_settings') THEN
        IF NOT EXISTS (SELECT 1 FROM public.platform_settings WHERE key = 'pro_shop_reservation_expiry_hours') THEN
            INSERT INTO public.platform_settings (key, value, updated_at)
            VALUES ('pro_shop_reservation_expiry_hours', '{"hours": 48}', NOW());
        ELSE
            UPDATE public.platform_settings 
            SET value = '{"hours": 48}', updated_at = NOW() 
            WHERE key = 'pro_shop_reservation_expiry_hours';
        END IF;

        IF NOT EXISTS (SELECT 1 FROM public.platform_settings WHERE key = 'equipment_standard_borrowing_hours') THEN
            INSERT INTO public.platform_settings (key, value, updated_at)
            VALUES ('equipment_standard_borrowing_hours', '{"hours": 72}', NOW());
        ELSE
            UPDATE public.platform_settings 
            SET value = '{"hours": 72}', updated_at = NOW() 
            WHERE key = 'equipment_standard_borrowing_hours';
        END IF;
    END IF;

END $$;

-- -----------------------------------------------------------------------------
-- 7. INDEXES FOR HIGH-PERFORMANCE SEARCH & FILTERING
-- -----------------------------------------------------------------------------
DO $$
BEGIN
    IF EXISTS (SELECT 1 FROM information_schema.tables WHERE table_schema = 'public' AND table_name = 'profiles') THEN
        CREATE INDEX IF NOT EXISTS idx_profiles_role ON public.profiles(role);
        CREATE INDEX IF NOT EXISTS idx_profiles_email ON public.profiles(email);
        CREATE INDEX IF NOT EXISTS idx_profiles_is_active ON public.profiles(is_active);
    END IF;

    IF EXISTS (SELECT 1 FROM information_schema.tables WHERE table_schema = 'public' AND table_name = 'store_orders') THEN
        CREATE INDEX IF NOT EXISTS idx_store_orders_member ON public.store_orders(member_id);
        CREATE INDEX IF NOT EXISTS idx_store_orders_payment_status ON public.store_orders(payment_status);
        CREATE INDEX IF NOT EXISTS idx_store_orders_collection_status ON public.store_orders(collection_status);
        CREATE INDEX IF NOT EXISTS idx_store_orders_expires_at ON public.store_orders(expires_at);
    END IF;

    IF EXISTS (SELECT 1 FROM information_schema.tables WHERE table_schema = 'public' AND table_name = 'equipment_reservations') THEN
        CREATE INDEX IF NOT EXISTS idx_equipment_res_member ON public.equipment_reservations(member_id);
        CREATE INDEX IF NOT EXISTS idx_equipment_res_status ON public.equipment_reservations(approval_status);
        CREATE INDEX IF NOT EXISTS idx_equipment_res_due_at ON public.equipment_reservations(due_at);
        CREATE INDEX IF NOT EXISTS idx_equipment_res_ref ON public.equipment_reservations(reference_number);
    END IF;

    -- Attendance Indexes
    IF EXISTS (SELECT 1 FROM pg_class c JOIN pg_namespace n ON n.oid = c.relnamespace WHERE n.nspname = 'public' AND c.relname = 'attendance' AND c.relkind = 'r') THEN
        CREATE INDEX IF NOT EXISTS idx_attendance_checkin ON public.attendance(check_in_time);
        CREATE INDEX IF NOT EXISTS idx_attendance_checkout ON public.attendance(check_out_time);
        CREATE INDEX IF NOT EXISTS idx_attendance_member_active ON public.attendance(member_id, check_out_time);
    END IF;

    IF EXISTS (SELECT 1 FROM pg_class c JOIN pg_namespace n ON n.oid = c.relnamespace WHERE n.nspname = 'public' AND c.relname = 'manual_attendance' AND c.relkind = 'r') THEN
        CREATE INDEX IF NOT EXISTS idx_manual_attendance_checkin ON public.manual_attendance(check_in_time);
        CREATE INDEX IF NOT EXISTS idx_manual_attendance_checkout ON public.manual_attendance(check_out_time);
    END IF;
END $$;

-- -----------------------------------------------------------------------------
-- 8. ROW LEVEL SECURITY POLICIES
-- -----------------------------------------------------------------------------
DO $$
BEGIN
    -- 8.1 Equipment Reservations
    IF EXISTS (SELECT 1 FROM information_schema.tables WHERE table_schema = 'public' AND table_name = 'equipment_reservations') THEN
        ALTER TABLE public.equipment_reservations ENABLE ROW LEVEL SECURITY;

        DROP POLICY IF EXISTS "Members can view own equipment reservations" ON public.equipment_reservations;
        DROP POLICY IF EXISTS "Members can reserve equipment" ON public.equipment_reservations;
        DROP POLICY IF EXISTS "Admins manage all equipment reservations" ON public.equipment_reservations;

        CREATE POLICY "Members can view own equipment reservations"
            ON public.equipment_reservations FOR SELECT
            USING (
                member_id = auth.uid() 
                OR EXISTS (
                    SELECT 1 FROM public.profiles 
                    WHERE profiles.id = auth.uid() AND profiles.role IN ('admin', 'trainer')
                )
            );

        CREATE POLICY "Members can reserve equipment"
            ON public.equipment_reservations FOR INSERT
            WITH CHECK (
                member_id = auth.uid() 
                OR EXISTS (
                    SELECT 1 FROM public.profiles 
                    WHERE profiles.id = auth.uid() AND profiles.role = 'admin'
                )
            );

        CREATE POLICY "Admins manage all equipment reservations"
            ON public.equipment_reservations FOR ALL
            USING (
                EXISTS (
                    SELECT 1 FROM public.profiles 
                    WHERE profiles.id = auth.uid() AND profiles.role = 'admin'
                )
            );
    END IF;

    -- 8.2 Pro Shop Store Orders
    IF EXISTS (SELECT 1 FROM information_schema.tables WHERE table_schema = 'public' AND table_name = 'store_orders') THEN
        ALTER TABLE public.store_orders ENABLE ROW LEVEL SECURITY;

        DROP POLICY IF EXISTS "Members can view own store orders" ON public.store_orders;
        DROP POLICY IF EXISTS "Members can place store orders" ON public.store_orders;
        DROP POLICY IF EXISTS "Admins manage all store orders" ON public.store_orders;

        CREATE POLICY "Members can view own store orders"
            ON public.store_orders FOR SELECT
            USING (
                member_id = auth.uid() 
                OR EXISTS (
                    SELECT 1 FROM public.profiles 
                    WHERE profiles.id = auth.uid() AND profiles.role IN ('admin', 'trainer')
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

        CREATE POLICY "Admins manage all store orders"
            ON public.store_orders FOR ALL
            USING (
                EXISTS (
                    SELECT 1 FROM public.profiles 
                    WHERE profiles.id = auth.uid() AND profiles.role = 'admin'
                )
            );
    END IF;

    -- 8.3 Attendance (Apply RLS only if base table)
    IF EXISTS (SELECT 1 FROM pg_class c JOIN pg_namespace n ON n.oid = c.relnamespace WHERE n.nspname = 'public' AND c.relname = 'attendance' AND c.relkind = 'r') THEN
        ALTER TABLE public.attendance ENABLE ROW LEVEL SECURITY;

        DROP POLICY IF EXISTS "Members can view own attendance" ON public.attendance;
        DROP POLICY IF EXISTS "Admins full management on attendance" ON public.attendance;

        CREATE POLICY "Members can view own attendance"
            ON public.attendance FOR SELECT
            USING (
                member_id = auth.uid() 
                OR EXISTS (
                    SELECT 1 FROM public.profiles 
                    WHERE profiles.id = auth.uid() AND profiles.role IN ('admin', 'trainer')
                )
            );

        CREATE POLICY "Admins full management on attendance"
            ON public.attendance FOR ALL
            USING (
                EXISTS (
                    SELECT 1 FROM public.profiles 
                    WHERE profiles.id = auth.uid() AND profiles.role = 'admin'
                )
            );
    END IF;

    -- 8.4 Manual Attendance
    IF EXISTS (SELECT 1 FROM pg_class c JOIN pg_namespace n ON n.oid = c.relnamespace WHERE n.nspname = 'public' AND c.relname = 'manual_attendance' AND c.relkind = 'r') THEN
        ALTER TABLE public.manual_attendance ENABLE ROW LEVEL SECURITY;

        DROP POLICY IF EXISTS "Members can view own manual attendance" ON public.manual_attendance;
        DROP POLICY IF EXISTS "Admins full management on manual attendance" ON public.manual_attendance;

        CREATE POLICY "Members can view own manual attendance"
            ON public.manual_attendance FOR SELECT
            USING (
                member_id = auth.uid() 
                OR EXISTS (
                    SELECT 1 FROM public.profiles 
                    WHERE profiles.id = auth.uid() AND profiles.role IN ('admin', 'trainer')
                )
            );

        CREATE POLICY "Admins full management on manual attendance"
            ON public.manual_attendance FOR ALL
            USING (
                EXISTS (
                    SELECT 1 FROM public.profiles 
                    WHERE profiles.id = auth.uid() AND profiles.role = 'admin'
                )
            );
    END IF;
END $$;

-- -----------------------------------------------------------------------------
-- 9. PERMISSIONS GRANTS
-- -----------------------------------------------------------------------------
DO $$
BEGIN
    IF EXISTS (SELECT 1 FROM information_schema.tables WHERE table_schema = 'public' AND table_name = 'store_orders') THEN
        GRANT SELECT, INSERT, UPDATE ON public.store_orders TO authenticated, service_role;
    END IF;
    IF EXISTS (SELECT 1 FROM information_schema.tables WHERE table_schema = 'public' AND table_name = 'equipment_reservations') THEN
        GRANT SELECT, INSERT, UPDATE ON public.equipment_reservations TO authenticated, service_role;
    END IF;
    IF EXISTS (SELECT 1 FROM information_schema.tables WHERE table_schema = 'public' AND table_name = 'attendance') THEN
        GRANT SELECT, INSERT, UPDATE, DELETE ON public.attendance TO authenticated, service_role;
    END IF;
    IF EXISTS (SELECT 1 FROM information_schema.tables WHERE table_schema = 'public' AND table_name = 'manual_attendance') THEN
        GRANT SELECT, INSERT, UPDATE, DELETE ON public.manual_attendance TO authenticated, service_role;
    END IF;
    IF EXISTS (SELECT 1 FROM information_schema.tables WHERE table_schema = 'public' AND table_name = 'notifications') THEN
        GRANT SELECT, INSERT, UPDATE, DELETE ON public.notifications TO authenticated, service_role;
    END IF;
    IF EXISTS (SELECT 1 FROM information_schema.tables WHERE table_schema = 'public' AND table_name = 'platform_settings') THEN
        GRANT SELECT ON public.platform_settings TO authenticated, anon, service_role;
    END IF;
END $$;

-- =============================================================================
-- VERIFICATION QUERIES (RUN AFTER EXECUTION)
-- =============================================================================
-- 1. Verify store_orders columns:
-- SELECT column_name, data_type FROM information_schema.columns WHERE table_name = 'store_orders' AND column_name IN ('payment_status', 'collection_status', 'expires_at', 'customer_name_snapshot');
-- 2. Verify equipment_reservations columns:
-- SELECT column_name, data_type FROM information_schema.columns WHERE table_name = 'equipment_reservations' AND column_name IN ('reference_number', 'approval_status', 'issued_at', 'due_at');
-- 3. Verify attendance columns:
-- SELECT column_name, data_type FROM information_schema.columns WHERE table_name = 'attendance' AND column_name IN ('check_out_time', 'duration_minutes', 'checked_out_by');
-- 4. Verify platform_settings:
-- SELECT key, value FROM public.platform_settings WHERE key IN ('pro_shop_reservation_expiry_hours', 'equipment_standard_borrowing_hours');
-- =============================================================================
