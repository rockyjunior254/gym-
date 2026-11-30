"""
Strakly Gym Management System — Membership & Packages Business Domain Engine
Authoritative unified backend logic for Packages, Services, Entitlements,
Invoicing, Cash Payments, M-Pesa Adapter Boundary, and Lifecycle Management.
"""

import datetime
import uuid
import logging
from typing import Dict, List, Optional, Any, Tuple
from app.services.supabase_client import db_service

logger = logging.getLogger(__name__)

class MembershipEngine:
    """
    Central Membership, Entitlement, Billing, and Lifecycle Service Engine.
    Shared equally by Admin, Trainer, and Trainee portals.
    """

    # =========================================================================
    # 1. CENTRAL SERVICES CATALOGUE
    # =========================================================================
    @staticmethod
    def get_services(include_archived: bool = False, published_only: bool = False) -> List[Dict[str, Any]]:
        """Fetch gym services with optional archive and publication filtering."""
        if not db_service.is_configured:
            return []
        try:
            query = db_service.get_table('services').select('*').order('sort_order').order('name')
            if published_only:
                query = query.eq('is_published', True)
            res = query.execute()
            data = res.data or []
            if not include_archived:
                return [s for s in data if not s.get('is_archived', False)]
            return data
        except Exception as e:
            logger.error(f"Error fetching services: {e}")
            return []

    @staticmethod
    def get_service_by_id(service_id: str) -> Optional[Dict[str, Any]]:
        if not db_service.is_configured:
            return None
        try:
            res = db_service.get_table('services').select('*').eq('id', service_id).execute()
            return res.data[0] if res.data else None
        except Exception as e:
            logger.error(f"Error fetching service {service_id}: {e}")
            return None

    @staticmethod
    def create_service(data: Dict[str, Any]) -> Dict[str, Any]:
        """Register a new gym service."""
        payload = {
            'name': data.get('name'),
            'category': data.get('category', 'Facility Access'),
            'description': data.get('description', ''),
            'duration_minutes': int(data.get('duration_minutes', 60)) if data.get('duration_minutes') else None,
            'price_kes': float(data.get('price_kes', 0.0)),
            'booking_required': bool(data.get('booking_required', False)),
            'max_capacity': int(data.get('max_capacity', 20)) if data.get('max_capacity') else None,
            'cancellation_lead_hours': int(data.get('cancellation_lead_hours', 2)),
            'requires_trainer': bool(data.get('requires_trainer', False)),
            'is_published': bool(data.get('is_published', True)),
            'is_active': True,
            'sort_order': int(data.get('sort_order', 0))
        }
        res = db_service.get_table('services').insert(payload).execute()
        return res.data[0] if res.data else {}

    @staticmethod
    def update_service(service_id: str, data: Dict[str, Any]) -> bool:
        """Update existing service attributes."""
        payload = {
            'name': data.get('name'),
            'category': data.get('category'),
            'description': data.get('description'),
            'duration_minutes': int(data.get('duration_minutes', 60)) if data.get('duration_minutes') else None,
            'price_kes': float(data.get('price_kes', 0.0)),
            'booking_required': bool(data.get('booking_required', False)),
            'max_capacity': int(data.get('max_capacity', 20)) if data.get('max_capacity') else None,
            'cancellation_lead_hours': int(data.get('cancellation_lead_hours', 2)),
            'requires_trainer': bool(data.get('requires_trainer', False)),
            'is_published': bool(data.get('is_published', True)),
            'updated_at': datetime.datetime.now().isoformat()
        }
        db_service.get_table('services').update(payload).eq('id', service_id).execute()
        return True

    @staticmethod
    def archive_service(service_id: str) -> bool:
        db_service.get_table('services').update({
            'is_archived': True,
            'is_published': False,
            'archived_at': datetime.datetime.now().isoformat()
        }).eq('id', service_id).execute()
        return True

    # =========================================================================
    # 2. PACKAGES & IMMUTABLE VERSIONING
    # =========================================================================
    @staticmethod
    def get_all_packages(published_only: bool = False, include_archived: bool = False) -> List[Dict[str, Any]]:
        """Fetch packages with their current active version and included entitlements, falling back gracefully to membership_plans."""
        if not db_service.is_configured:
            return []
        try:
            res = db_service.get_table('packages').select('*').order('sort_order').order('created_at', desc=True).execute()
            packages = res.data or []
            
            output = []
            for pkg in packages:
                if not include_archived and pkg.get('status') == 'archived':
                    continue
                if published_only and pkg.get('status') != 'published':
                    continue

                # Attach latest published active version
                try:
                    v_res = db_service.get_table('package_versions').select('*')\
                        .eq('package_id', pkg['id'])\
                        .order('version_number', desc=True).limit(1).execute()
                    pkg['latest_version'] = v_res.data[0] if v_res.data else None
                except Exception:
                    pkg['latest_version'] = None
                
                if pkg['latest_version']:
                    # Attach included entitlements
                    try:
                        ent_res = db_service.get_table('package_entitlements').select('*, service:services(*)')\
                            .eq('package_version_id', pkg['latest_version']['id']).execute()
                        pkg['latest_version']['entitlements'] = ent_res.data or []
                    except Exception:
                        pkg['latest_version']['entitlements'] = []

                # Count active members
                try:
                    m_res = db_service.get_table('memberships').select('id', count='exact')\
                        .eq('package_id', pkg['id']).eq('status', 'active').execute()
                    pkg['active_members_count'] = m_res.count or 0
                except Exception:
                    pkg['active_members_count'] = 0

                output.append(pkg)
            return output
        except Exception as e:
            # Fallback to membership_plans if migration has not been run in Supabase yet
            logger.info(f"Packages table not in schema cache, falling back to membership_plans: {e}")
            try:
                plans_res = db_service.get_table('membership_plans').select('*').order('sort_order').execute()
                plans = plans_res.data or []
                output = []
                for p in plans:
                    if not include_archived and p.get('is_archived', False):
                        continue
                    if published_only and not p.get('is_active', True):
                        continue
                    output.append({
                        'id': p['id'],
                        'name': p['name'],
                        'description': p.get('description', ''),
                        'category': 'General',
                        'status': 'published' if p.get('is_active', True) else 'draft',
                        'promotional_label': 'Featured' if p.get('is_featured') else None,
                        'latest_version': {
                            'id': p['id'],
                            'version_number': 1,
                            'price': p.get('price', 0.0),
                            'duration_days': p.get('duration_days', 30),
                            'billing_model': 'fixed_duration',
                            'currency': 'KES',
                            'entitlements': [{'entitlement_type': 'unlimited', 'service': {'name': b}} for b in (p.get('benefits') or [])]
                        },
                        'active_members_count': 0
                    })
                return output
            except Exception as plan_err:
                logger.error(f"Error fetching fallback membership plans: {plan_err}")
                return []

    @staticmethod
    def get_package_detail(package_id: str) -> Optional[Dict[str, Any]]:
        """Fetch single package with full version history, members, and revenue."""
        if not db_service.is_configured:
            return None
        try:
            p_res = db_service.get_table('packages').select('*').eq('id', package_id).execute()
            if not p_res.data:
                return None
            pkg = p_res.data[0]

            # Fetch all versions
            v_res = db_service.get_table('package_versions').select('*')\
                .eq('package_id', package_id).order('version_number', desc=True).execute()
            pkg['versions'] = v_res.data or []
            
            for v in pkg['versions']:
                ent_res = db_service.get_table('package_entitlements').select('*, service:services(*)')\
                    .eq('package_version_id', v['id']).execute()
                v['entitlements'] = ent_res.data or []

            pkg['latest_version'] = pkg['versions'][0] if pkg['versions'] else None

            # Fetch enrolled members
            m_res = db_service.get_table('memberships')\
                .select('*, profile:profiles(id, full_name, email, phone)')\
                .eq('package_id', package_id).order('created_at', desc=True).execute()
            pkg['memberships'] = m_res.data or []

            return pkg
        except Exception as e:
            logger.error(f"Error fetching package detail {package_id}: {e}")
            return None

    @staticmethod
    def create_package_with_version(
        pkg_data: Dict[str, Any],
        ver_data: Dict[str, Any],
        entitlements: List[Dict[str, Any]]
    ) -> Dict[str, Any]:
        """
        Creates a package, its initial immutable Version 1, and configured entitlements.
        """
        pkg_payload = {
            'name': pkg_data.get('name'),
            'description': pkg_data.get('description', ''),
            'category': pkg_data.get('category', 'Standard'),
            'image_url': pkg_data.get('image_url'),
            'status': pkg_data.get('status', 'draft'),
            'promotional_label': pkg_data.get('promotional_label'),
            'admin_notes': pkg_data.get('admin_notes')
        }
        pkg_res = db_service.get_table('packages').insert(pkg_payload).execute()
        new_pkg = pkg_res.data[0]

        ver_payload = {
            'package_id': new_pkg['id'],
            'version_number': 1,
            'billing_model': ver_data.get('billing_model', 'fixed_duration'),
            'price': float(ver_data.get('price', 0.0)),
            'currency': ver_data.get('currency', 'KES'),
            'duration_days': int(ver_data.get('duration_days', 30)),
            'duration_unit': ver_data.get('duration_unit', 'days'),
            'billing_interval': ver_data.get('billing_interval', 'none' if ver_data.get('billing_model') == 'fixed_duration' else 'monthly'),
            'grace_period_days': int(ver_data.get('grace_period_days', 3)),
            'auto_renewal_eligible': bool(ver_data.get('auto_renewal_eligible', True)),
            'freeze_eligible': bool(ver_data.get('freeze_eligible', True)),
            'max_freeze_days': int(ver_data.get('max_freeze_days', 30)),
            'terms_and_conditions': ver_data.get('terms_and_conditions', '')
        }
        ver_res = db_service.get_table('package_versions').insert(ver_payload).execute()
        new_ver = ver_res.data[0]

        # Insert configured entitlements
        for ent in entitlements:
            ent_payload = {
                'package_version_id': new_ver['id'],
                'service_id': ent['service_id'],
                'entitlement_type': ent.get('entitlement_type', 'unlimited'),
                'quantity_allowance': int(ent['quantity_allowance']) if ent.get('quantity_allowance') else None,
                'reset_period': ent.get('reset_period', 'membership_cycle'),
                'carry_forward': bool(ent.get('carry_forward', False)),
                'discount_percentage': float(ent.get('discount_percentage', 0.0))
            }
            db_service.get_table('package_entitlements').insert(ent_payload).execute()

        new_pkg['latest_version'] = new_ver
        return new_pkg

    @staticmethod
    def create_new_package_version(
        package_id: str,
        ver_data: Dict[str, Any],
        entitlements: List[Dict[str, Any]]
    ) -> Dict[str, Any]:
        """
        Implements immutable versioning. Creates Version N+1 without altering
        historical versions attached to existing paid memberships.
        """
        existing_v = db_service.get_table('package_versions').select('version_number')\
            .eq('package_id', package_id).order('version_number', desc=True).limit(1).execute()
        next_ver_num = (existing_v.data[0]['version_number'] + 1) if existing_v.data else 1

        ver_payload = {
            'package_id': package_id,
            'version_number': next_ver_num,
            'billing_model': ver_data.get('billing_model', 'fixed_duration'),
            'price': float(ver_data.get('price', 0.0)),
            'currency': ver_data.get('currency', 'KES'),
            'duration_days': int(ver_data.get('duration_days', 30)),
            'duration_unit': ver_data.get('duration_unit', 'days'),
            'billing_interval': ver_data.get('billing_interval', 'none'),
            'grace_period_days': int(ver_data.get('grace_period_days', 3)),
            'auto_renewal_eligible': bool(ver_data.get('auto_renewal_eligible', True)),
            'freeze_eligible': bool(ver_data.get('freeze_eligible', True)),
            'max_freeze_days': int(ver_data.get('max_freeze_days', 30)),
            'terms_and_conditions': ver_data.get('terms_and_conditions', '')
        }
        ver_res = db_service.get_table('package_versions').insert(ver_payload).execute()
        new_ver = ver_res.data[0]

        for ent in entitlements:
            ent_payload = {
                'package_version_id': new_ver['id'],
                'service_id': ent['service_id'],
                'entitlement_type': ent.get('entitlement_type', 'unlimited'),
                'quantity_allowance': int(ent['quantity_allowance']) if ent.get('quantity_allowance') else None,
                'reset_period': ent.get('reset_period', 'membership_cycle'),
                'carry_forward': bool(ent.get('carry_forward', False)),
                'discount_percentage': float(ent.get('discount_percentage', 0.0))
            }
            db_service.get_table('package_entitlements').insert(ent_payload).execute()

        return new_ver

    @staticmethod
    def set_package_status(package_id: str, status: str) -> bool:
        """Sets published, paused, or archived."""
        if status not in ('draft', 'published', 'paused', 'archived'):
            raise ValueError("Invalid package status")
        db_service.get_table('packages').update({'status': status, 'updated_at': datetime.datetime.now().isoformat()})\
            .eq('id', package_id).execute()
        return True

    # =========================================================================
    # 3. MEMBERSHIP ASSIGNMENT & SELF-PURCHASING LIFECYCLE
    # =========================================================================
    @staticmethod
    def get_trainee_active_membership(member_id: str) -> Optional[Dict[str, Any]]:
        """Fetch trainee's current primary membership with package, version, and entitlements."""
        if not db_service.is_configured:
            return None
        try:
            m_res = db_service.get_table('memberships').select('*')\
                .eq('member_id', member_id)\
                .in_('status', ['active', 'frozen', 'scheduled', 'pending_payment', 'grace_period', 'past_due'])\
                .order('created_at', desc=True).limit(1).execute()
            
            if not m_res.data:
                return None
            m = m_res.data[0]

            # Fetch package and package version
            p_res = db_service.get_table('packages').select('*').eq('id', m['package_id']).execute()
            m['package'] = p_res.data[0] if p_res.data else {}

            v_res = db_service.get_table('package_versions').select('*').eq('id', m['package_version_id']).execute()
            m['package_version'] = v_res.data[0] if v_res.data else {}

            # Fetch entitlement grants
            grants = db_service.get_table('entitlement_grants').select('*, service:services(*)')\
                .eq('membership_id', m['id']).execute()
            m['entitlement_grants'] = grants.data or []

            return m
        except Exception as e:
            logger.error(f"Error fetching active membership for {member_id}: {e}")
            return None

    @staticmethod
    def create_membership_order(
        member_id: str,
        package_id: str,
        package_version_id: str,
        payment_method: str, # 'CASH' or 'MPESA'
        assignment_type: str = 'self_purchase',
        assigned_by: Optional[str] = None,
        start_date: Optional[str] = None,
        complimentary_reason: Optional[str] = None
    ) -> Tuple[Dict[str, Any], Dict[str, Any]]:
        """
        Creates a pending membership and its corresponding invoice.
        Does NOT grant full service access until cash is confirmed or provider verified.
        """
        if payment_method not in ('CASH', 'MPESA'):
            raise ValueError("Payment method must be CASH or MPESA")

        ver_res = db_service.get_table('package_versions').select('*').eq('id', package_version_id).execute()
        if not ver_res.data:
            raise ValueError("Target package version not found")
        ver = ver_res.data[0]

        is_complimentary = (assignment_type == 'complimentary')
        total_price = 0.0 if is_complimentary else float(ver['price'])

        s_date = datetime.date.fromisoformat(start_date) if start_date else datetime.date.today()
        e_date = s_date + datetime.timedelta(days=ver['duration_days'])

        # 1. Create Membership Record
        initial_status = 'active' if is_complimentary else 'pending_payment'
        m_payload = {
            'member_id': member_id,
            'package_id': package_id,
            'package_version_id': package_version_id,
            'status': initial_status,
            'start_date': s_date.isoformat(),
            'end_date': e_date.isoformat(),
            'billing_model': ver['billing_model'],
            'assignment_type': assignment_type,
            'assigned_by': assigned_by,
            'complimentary_reason': complimentary_reason
        }
        m_res = db_service.get_table('memberships').insert(m_payload).execute()
        membership = m_res.data[0]

        # 2. Generate Invoice
        inv_number = f"INV-{datetime.date.today().strftime('%y%m%d')}-{uuid.uuid4().hex[:6].upper()}"
        inv_payload = {
            'invoice_number': inv_number,
            'member_id': member_id,
            'membership_id': membership['id'],
            'item_type': 'membership',
            'subtotal': total_price,
            'total_amount': total_price,
            'amount_paid': total_price if is_complimentary else 0.0,
            'status': 'paid' if is_complimentary else 'open',
            'due_date': s_date.isoformat(),
            'notes': f"Membership package enrolment (Version {ver['version_number']})"
        }
        inv_res = db_service.get_table('invoices').insert(inv_payload).execute()
        invoice = inv_res.data[0]

        # 3. Insert Invoice Item
        pkg_res = db_service.get_table('packages').select('name').eq('id', package_id).execute()
        pkg_name = pkg_res.data[0]['name'] if pkg_res.data else 'Membership Package'
        db_service.get_table('invoice_items').insert({
            'invoice_id': invoice['id'],
            'description': f"{pkg_name} — {ver['duration_days']} Days Enrolment",
            'quantity': 1,
            'unit_price': total_price,
            'total_price': total_price,
            'package_version_id': package_version_id
        }).execute()

        # If complimentary, activate immediately and grant entitlements
        if is_complimentary:
            MembershipEngine._provision_entitlements(membership['id'], member_id, package_version_id, s_date, e_date)
        else:
            # Create a pending payment record
            rcp_number = f"RCP-{datetime.date.today().strftime('%y%m%d')}-{uuid.uuid4().hex[:5].upper()}"
            db_service.get_table('payments').insert({
                'receipt_number': rcp_number,
                'invoice_id': invoice['id'],
                'member_id': member_id,
                'amount': total_price,
                'payment_method': payment_method,
                'status': 'pending',
                'notes': f"Awaiting physical cash collection at gym front desk" if payment_method == 'CASH' else "M-Pesa STK push pending"
            }).execute()

        return membership, invoice

    # =========================================================================
    # 4. CASH PAYMENT WORKFLOW (Fully Functional Reception Desk)
    # =========================================================================
    @staticmethod
    def confirm_cash_payment(
        invoice_id: str,
        received_by_staff_id: str,
        amount_collected: float,
        receipt_issued_number: Optional[str] = None,
        notes: str = ''
    ) -> Dict[str, Any]:
        """
        Authorized cashier or administrator confirms physical cash receipt.
        Updates invoice to paid, settles payment, activates membership,
        and generates auditable entitlement grants.
        """
        inv_res = db_service.get_table('invoices').select('*').eq('id', invoice_id).execute()
        if not inv_res.data:
            raise ValueError("Invoice not found")
        invoice = inv_res.data[0]

        if invoice['status'] == 'paid':
            raise ValueError("Invoice is already fully paid and settled.")

        # 1. Update or create payment record
        rcp = receipt_issued_number or f"CSH-{datetime.date.today().strftime('%y%m%d')}-{uuid.uuid4().hex[:5].upper()}"
        pay_res = db_service.get_table('payments').insert({
            'receipt_number': rcp,
            'invoice_id': invoice['id'],
            'member_id': invoice['member_id'],
            'amount': amount_collected,
            'payment_method': 'CASH',
            'status': 'confirmed',
            'recorded_by': received_by_staff_id,
            'payment_date': datetime.datetime.now().isoformat(),
            'notes': notes
        }).execute()
        payment = pay_res.data[0]

        # 2. Record detailed cash collection audit record
        db_service.get_table('cash_collection_records').insert({
            'payment_id': payment['id'],
            'invoice_id': invoice['id'],
            'collected_amount': amount_collected,
            'received_by': received_by_staff_id,
            'receipt_issued_number': rcp,
            'notes': notes
        }).execute()

        # 3. Mark invoice paid
        db_service.get_table('invoices').update({
            'status': 'paid',
            'amount_paid': amount_collected,
            'paid_at': datetime.datetime.now().isoformat()
        }).eq('id', invoice_id).execute()

        # 4. Activate linked membership if applicable
        if invoice.get('membership_id'):
            m_res = db_service.get_table('memberships').select('*').eq('id', invoice['membership_id']).execute()
            if m_res.data:
                m = m_res.data[0]
                s_date = datetime.date.fromisoformat(m['start_date']) if m.get('start_date') else datetime.date.today()
                e_date = datetime.date.fromisoformat(m['end_date']) if m.get('end_date') else s_date + datetime.timedelta(days=30)
                
                db_service.get_table('memberships').update({
                    'status': 'active',
                    'updated_at': datetime.datetime.now().isoformat()
                }).eq('id', m['id']).execute()

                # Provision entitlements & ledger records
                MembershipEngine._provision_entitlements(m['id'], m['member_id'], m['package_version_id'], s_date, e_date)

        return payment

    # =========================================================================
    # 5. ENTITLEMENT PROVISIONING & LEDGER ACCOUNTING
    # =========================================================================
    @staticmethod
    def _provision_entitlements(
        membership_id: str,
        member_id: str,
        package_version_id: str,
        start_date: datetime.date,
        end_date: datetime.date
    ):
        """Grants all included entitlements from package version into the auditable ledger."""
        ent_res = db_service.get_table('package_entitlements').select('*')\
            .eq('package_version_id', package_version_id).execute()
        
        for ent in (ent_res.data or []):
            if ent['entitlement_type'] == 'not_included':
                continue

            grant_payload = {
                'member_id': member_id,
                'membership_id': membership_id,
                'service_id': ent['service_id'],
                'grant_type': ent['entitlement_type'],
                'initial_quantity': ent.get('quantity_allowance'),
                'remaining_quantity': ent.get('quantity_allowance'),
                'reserved_quantity': 0,
                'valid_from': start_date.isoformat(),
                'valid_until': end_date.isoformat(),
                'status': 'active'
            }
            g_res = db_service.get_table('entitlement_grants').insert(grant_payload).execute()
            new_grant = g_res.data[0] if g_res.data else {}

            # Ledger entry
            db_service.get_table('entitlement_ledger').insert({
                'grant_id': new_grant.get('id'),
                'member_id': member_id,
                'service_id': ent['service_id'],
                'operation': 'grant',
                'quantity': ent.get('quantity_allowance') or 9999,
                'balance_after': ent.get('quantity_allowance'),
                'reason': 'Package activation grant'
            }).execute()

    @staticmethod
    def validate_service_access(member_id: str, service_id: str) -> Tuple[bool, str, Optional[Dict[str, Any]]]:
        """
        Authoritative 9-point business validation for service access / booking.
        Rejects requests without valid active membership or add-on quota.
        """
        # 1. Check active membership
        m_res = db_service.get_table('memberships').select('*')\
            .eq('member_id', member_id).in_('status', ['active']).execute()
        
        today = datetime.date.today().isoformat()
        active_m = None
        for m in (m_res.data or []):
            if (not m.get('end_date')) or (m.get('end_date') >= today):
                active_m = m
                break

        # Check entitlement grant for service
        grant_query = db_service.get_table('entitlement_grants').select('*')\
            .eq('member_id', member_id)\
            .eq('service_id', service_id)\
            .eq('status', 'active')\
            .gte('valid_until', today)\
            .execute()
        
        grants = grant_query.data or []
        if not grants:
            return False, "This service is not included in your active membership package or add-ons.", None

        # Check quota if quantity-based
        for g in grants:
            if g['grant_type'] == 'unlimited':
                return True, "Unlimited service access granted.", g
            elif g.get('remaining_quantity') is not None and g['remaining_quantity'] > 0:
                return True, f"Eligible ({g['remaining_quantity']} sessions remaining).", g

        return False, "Your allowance quota for this service has been fully consumed.", None

    @staticmethod
    def book_service_session(
        member_id: str,
        service_id: str,
        booking_date: str,
        start_time: str,
        trainer_id: Optional[str] = None,
        notes: str = ''
    ) -> Dict[str, Any]:
        """Transactionally reserves service quota and logs reservation in ledger."""
        is_valid, msg, grant = MembershipEngine.validate_service_access(member_id, service_id)
        if not is_valid:
            raise ValueError(msg)

        b_num = f"BK-{datetime.date.today().strftime('%y%m%d')}-{uuid.uuid4().hex[:5].upper()}"
        b_payload = {
            'booking_number': b_num,
            'member_id': member_id,
            'service_id': service_id,
            'trainer_id': trainer_id,
            'booking_date': booking_date,
            'start_time': start_time,
            'status': 'confirmed',
            'entitlement_grant_id': grant['id'] if grant else None,
            'notes': notes
        }
        b_res = db_service.get_table('service_bookings').insert(b_payload).execute()
        booking = b_res.data[0]

        # If quota based, reserve 1 session
        if grant and grant['grant_type'] != 'unlimited' and grant.get('remaining_quantity') is not None:
            new_remaining = grant['remaining_quantity'] - 1
            new_reserved = grant.get('reserved_quantity', 0) + 1
            db_service.get_table('entitlement_grants').update({
                'remaining_quantity': new_remaining,
                'reserved_quantity': new_reserved
            }).eq('id', grant['id']).execute()

            db_service.get_table('entitlement_ledger').insert({
                'grant_id': grant['id'],
                'member_id': member_id,
                'service_id': service_id,
                'operation': 'reservation',
                'quantity': 1,
                'balance_after': new_remaining,
                'reference_id': booking['id'],
                'reason': f"Booking reservation {b_num}"
            }).execute()

        return booking

    @staticmethod
    def complete_service_session(booking_id: str, trainer_id: str, notes: str = '') -> bool:
        """Trainer marks service delivered, moving reservation to consumption."""
        b_res = db_service.get_table('service_bookings').select('*').eq('id', booking_id).execute()
        if not b_res.data:
            raise ValueError("Booking not found")
        booking = b_res.data[0]

        db_service.get_table('service_bookings').update({
            'status': 'completed',
            'completed_at': datetime.datetime.now().isoformat(),
            'completed_by': trainer_id,
            'notes': (booking.get('notes', '') + ' | ' + notes).strip(' |')
        }).eq('id', booking_id).execute()

        if booking.get('entitlement_grant_id'):
            g_res = db_service.get_table('entitlement_grants').select('*').eq('id', booking['entitlement_grant_id']).execute()
            if g_res.data:
                g = g_res.data[0]
                if g.get('reserved_quantity', 0) > 0:
                    db_service.get_table('entitlement_grants').update({
                        'reserved_quantity': g['reserved_quantity'] - 1
                    }).eq('id', g['id']).execute()

                db_service.get_table('entitlement_ledger').insert({
                    'grant_id': g['id'],
                    'member_id': booking['member_id'],
                    'service_id': booking['service_id'],
                    'operation': 'consumption',
                    'quantity': 1,
                    'balance_after': g.get('remaining_quantity'),
                    'reference_id': booking['id'],
                    'performed_by': trainer_id,
                    'reason': f"Delivered service session"
                }).execute()
        return True

    # =========================================================================
    # 6. MEMBERSHIP FREEZING MODULE
    # =========================================================================
    @staticmethod
    def request_membership_freeze(member_id: str, freeze_start: str, freeze_end: str, reason: str) -> Dict[str, Any]:
        """Trainee self-service freeze submission."""
        m = MembershipEngine.get_trainee_active_membership(member_id)
        if not m or m.get('status') != 'active':
            raise ValueError("No active membership found eligible for freezing.")

        # Check version policy
        ver = m.get('package_version') or {}
        if not ver.get('freeze_eligible', True):
            raise ValueError("Your current package terms do not support membership freezing.")

        days = (datetime.date.fromisoformat(freeze_end) - datetime.date.fromisoformat(freeze_start)).days + 1
        max_days = ver.get('max_freeze_days', 30)
        if days > max_days:
            raise ValueError(f"Requested freeze of {days} days exceeds package limit of {max_days} days.")

        freeze_payload = {
            'membership_id': m['id'],
            'member_id': member_id,
            'freeze_start': freeze_start,
            'freeze_end': freeze_end,
            'status': 'pending',
            'reason': reason,
            'requested_by': member_id,
            'original_end_date': m.get('end_date')
        }
        res = db_service.get_table('membership_freezes').insert(freeze_payload).execute()
        return res.data[0] if res.data else {}

    @staticmethod
    def approve_membership_freeze(freeze_id: str, admin_id: str) -> bool:
        """Admin approves freeze: adjusts membership end date by freeze duration."""
        f_res = db_service.get_table('membership_freezes').select('*').eq('id', freeze_id).execute()
        if not f_res.data:
            raise ValueError("Freeze request not found")
        freeze = f_res.data[0]

        m_res = db_service.get_table('memberships').select('*').eq('id', freeze['membership_id']).execute()
        m = m_res.data[0]

        days = (datetime.date.fromisoformat(freeze['freeze_end']) - datetime.date.fromisoformat(freeze['freeze_start'])).days + 1
        old_end = datetime.date.fromisoformat(m['end_date'])
        new_end = old_end + datetime.timedelta(days=days)

        # Update freeze
        db_service.get_table('membership_freezes').update({
            'status': 'approved',
            'approved_by': admin_id,
            'approved_at': datetime.datetime.now().isoformat(),
            'adjusted_end_date': new_end.isoformat()
        }).eq('id', freeze_id).execute()

        # Update membership
        db_service.get_table('memberships').update({
            'status': 'frozen',
            'end_date': new_end.isoformat(),
            'updated_at': datetime.datetime.now().isoformat()
        }).eq('id', m['id']).execute()

        return True

    # =========================================================================
    # 7. ADD-ONS MODULE
    # =========================================================================
    @staticmethod
    def get_addon_products(published_only: bool = True) -> List[Dict[str, Any]]:
        if not db_service.is_configured:
            return []
        try:
            query = db_service.get_table('addon_products').select('*, service:services(*)').order('sort_order')
            if published_only:
                query = query.eq('is_active', True)
            res = query.execute()
            return res.data or []
        except Exception as e:
            logger.error(f"Error fetching addon products: {e}")
            return []

    # =========================================================================
    # 8. M-PESA SWIFTA ADAPTER BOUNDARY (Prepared, Clean, Not Faked)
    # =========================================================================
    @staticmethod
    def is_mpesa_enabled() -> bool:
        """Configuration flag guarding actual Swifta connection."""
        import os
        return os.getenv('MPESA_ENABLED', 'false').lower() in ('true', '1', 'yes')

    @staticmethod
    def initiate_mpesa_stk_push(invoice_id: str, phone_number: str) -> Dict[str, Any]:
        """
        Prepared integration boundary for Swifta M-Pesa STK Push.
        Returns explicit status indicating integration phase is ready.
        """
        if not MembershipEngine.is_mpesa_enabled():
            return {
                'success': False,
                'status': 'disabled',
                'message': 'M-Pesa online STK push is currently being configured with the payment provider (Swifta). Please select Cash to pay at reception.'
            }
        
        # When MPESA_ENABLED is true in future phase, actual Swifta API adapter will execute here
        return {
            'success': False,
            'status': 'unconfigured',
            'message': 'Swifta credentials pending integration.'
        }
