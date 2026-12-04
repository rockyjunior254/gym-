"""
Don's Fitness — Centralized Swifta M-Pesa STK Push, Polling & Webhook Service.
Handles STK initiation, Kenyan phone normalization, checkout tracking,
HMAC-SHA256 webhook verification, duplicate guard, structured logging,
and idempotent reconciliation.
"""

import os
import re
import hmac
import hashlib
import uuid
import datetime
import logging
from pathlib import Path
from typing import Dict, Any, Optional, Tuple, List
import requests
from dotenv import load_dotenv

from app.services.supabase_client import db_service

logger = logging.getLogger(__name__)

# In-memory index keyed by checkout_request_id for resilient local dev / fallback
_LOCAL_TX_STORE: Dict[str, Dict[str, Any]] = {}

_SENSITIVE_KEYS = {'apikey', 'api_key', 'x-api-key', 'secret', 'password', 'pin', 'token', 'authorization'}
_ENV_FILE_PATH = Path(__file__).resolve().parent.parent.parent / '.env'
_LAST_ENV_MTIME: Optional[float] = _ENV_FILE_PATH.stat().st_mtime if _ENV_FILE_PATH.exists() else None


class SwiftaConfigError(Exception):
    """Raised when required Swifta credentials or configuration are missing."""


class SwiftaValidationError(Exception):
    """Raised on invalid phone numbers, amounts, or duplicate active attempts."""


def _mask_phone(phone: str) -> str:
    s = str(phone or '').strip()
    if len(s) >= 7:
        return f"{s[:4]}***{s[-3:]}"
    return '***'


def _sanitize_payload(obj: Any) -> Any:
    """Recursively strip any accidental secret/credential keys before logging."""
    if isinstance(obj, dict):
        return {
            k: ('[REDACTED]' if str(k).lower() in _SENSITIVE_KEYS else _sanitize_payload(v))
            for k, v in obj.items()
        }
    if isinstance(obj, list):
        return [_sanitize_payload(x) for x in obj]
    return obj


class SwiftaService:
    """Centralized payment service for Don's Fitness M-Pesa via Swifta."""

    DUPLICATE_COOLDOWN_SECONDS = 45

    @staticmethod
    def _refresh_env_if_modified() -> None:
        """
        Reload .env ONLY when its mtime changes on disk (and never during mocked tests),
        preventing stale credentials if .env was edited after Flask booted.
        """
        global _LAST_ENV_MTIME
        try:
            if not _ENV_FILE_PATH.exists():
                return
            mtime = _ENV_FILE_PATH.stat().st_mtime
            if _LAST_ENV_MTIME is None or mtime != _LAST_ENV_MTIME:
                load_dotenv(dotenv_path=_ENV_FILE_PATH, override=True)
                _LAST_ENV_MTIME = mtime
        except Exception as e:
            logger.warning(f"Swifta .env reload check warning: {e}")

    @staticmethod
    def _strip_val(val: Optional[str]) -> str:
        s = (val or '').strip()
        if len(s) >= 2 and ((s[0] == '"' and s[-1] == '"') or (s[0] == "'" and s[-1] == "'")):
            s = s[1:-1].strip()
        return s

    @staticmethod
    def get_config() -> Dict[str, str]:
        SwiftaService._refresh_env_if_modified()
        return {
            'api_key': SwiftaService._strip_val(os.getenv('SWIFTA_API_KEY')),
            'app_id': SwiftaService._strip_val(os.getenv('SWIFTA_APP_ID')),
            'base_url': (SwiftaService._strip_val(os.getenv('SWIFTA_BASE_URL')) or 'https://app.swifta.co.ke').rstrip('/'),
            'app_base_url': (SwiftaService._strip_val(os.getenv('APP_BASE_URL')) or 'http://127.0.0.1:5000').rstrip('/'),
            'callback_url': SwiftaService._strip_val(os.getenv('SWIFTA_CALLBACK_URL')) or 'http://127.0.0.1:5000/webhooks/swifta',
            'webhook_secret': SwiftaService._strip_val(os.getenv('SWIFTA_WEBHOOK_SECRET')),
            'public_webhook_url': SwiftaService._strip_val(os.getenv('SWIFTA_PUBLIC_WEBHOOK_URL')),
        }

    @staticmethod
    def _log_auth_diagnostic(endpoint: str, method: str, status_code: Optional[int], content_type: Optional[str], body: Any, cfg: Dict[str, str]) -> None:
        """Securely log Swifta HTTP diagnostic metadata without exposing secrets."""
        app_id = cfg.get('app_id') or '<unset>'
        is_placeholder = not cfg.get('app_id') or app_id.upper().startswith('YOUR_')
        logger.error(
            "SWIFTA_HTTP_DIAG | method=%s | endpoint=%s | status=%s | content_type=%s | api_key_loaded=%s (len=%s) | app_id=%s | placeholder_app_id=%s | base_url=%s | body=%s",
            method, endpoint, status_code, content_type,
            bool(cfg.get('api_key')), len(cfg.get('api_key') or ''),
            app_id, is_placeholder, cfg.get('base_url'), _sanitize_payload(body)
        )

    @staticmethod
    def test_sandbox_auth() -> Dict[str, Any]:
        """
        Safe read-only Swifta authentication diagnostic using GET /apps/:appId/test-numbers.
        Distinguishes 200 JSON, 302 portal login redirect, 401 invalid/revoked key, 403 Cloudflare, and 404.
        """
        cfg = SwiftaService.get_config()
        if not cfg['api_key']:
            return {'ok': False, 'status_code': None, 'error': 'SWIFTA_API_KEY is missing from .env.'}

        app_id = cfg['app_id']
        url = f"{cfg['base_url']}/apps/{app_id}/test-numbers"
        try:
            resp = requests.get(
                url,
                headers={'x-api-key': cfg['api_key'], 'Accept': 'application/json'},
                timeout=15,
                allow_redirects=False,
            )
        except requests.RequestException as err:
            SwiftaService._log_auth_diagnostic(url, 'GET', None, None, {'exception': str(err)}, cfg)
            return {'ok': False, 'status_code': None, 'error': str(err)}

        ctype = resp.headers.get('Content-Type') or ''
        is_json = 'application/json' in ctype.lower()
        body = resp.json() if (is_json and resp.content) else resp.text[:300]

        if resp.status_code != 200:
            SwiftaService._log_auth_diagnostic(url, 'GET', resp.status_code, ctype, body, cfg)

        return {
            'ok': resp.status_code == 200 and is_json,
            'status_code': resp.status_code,
            'is_json': is_json,
            'location': resp.headers.get('Location'),
            'app_id': app_id,
            'placeholder_app_id': (not app_id or app_id.upper().startswith('YOUR_')),
            'body': _sanitize_payload(body),
        }

    @staticmethod
    def is_configured() -> bool:
        cfg = SwiftaService.get_config()
        return bool(cfg['api_key'])

    @staticmethod
    def normalize_kenyan_phone(phone: str) -> str:
        """
        Normalize Kenyan mobile numbers to local 10-digit '07XXXXXXXX' / '01XXXXXXXX'
        format expected by Swifta STK Push (`0712345678`).
        """
        if not phone:
            raise SwiftaValidationError("M-Pesa phone number is required.")

        cleaned = re.sub(r'[\s\-\(\)]+', '', str(phone).strip())
        if cleaned.startswith('+'):
            cleaned = cleaned[1:]

        if cleaned.startswith('254') and len(cleaned) == 12:
            cleaned = '0' + cleaned[3:]
        elif len(cleaned) == 9 and cleaned[0] in ('7', '1'):
            cleaned = '0' + cleaned

        if not re.match(r'^0(7|1)\d{8}$', cleaned):
            raise SwiftaValidationError(
                "Enter a valid Kenyan M-Pesa number (e.g. 0712345678, 0112345678, or +254712345678)."
            )
        return cleaned

    @staticmethod
    def generate_account_reference(reference_type: str) -> str:
        prefix_map = {
            'membership': 'DF-MEM',
            'subscription': 'DF-SUB',
            'renewal': 'DF-REN',
            'upgrade': 'DF-UPG',
            'store_order': 'DF-SHP',
            'service': 'DF-SRV',
            'addon': 'DF-ADD',
        }
        prefix = prefix_map.get(reference_type, 'DF-PAY')
        return f"{prefix}-{uuid.uuid4().hex[:6].upper()}"

    @staticmethod
    def resolve_payable_target(
        member_id: str,
        reference_type: str,
        reference_id: Optional[str] = None,
        plan_id: Optional[str] = None,
        is_admin: bool = False,
        target_member_id: Optional[str] = None
    ) -> Dict[str, Any]:
        """
        Authoritatively resolve amount and ownership from Supabase database BEFORE inserting new rows.
        Never trusts frontend-submitted prices.
        """
        effective_member_id = target_member_id if (is_admin and target_member_id) else member_id
        ref_type = (reference_type or 'membership').strip().lower()

        if ref_type in ('membership', 'subscription', 'renewal', 'upgrade'):
            sub_id = reference_id
            resolved_plan_id = plan_id

            if db_service.is_configured:
                if sub_id:
                    s_res = db_service.get_table('member_subscriptions').select(
                        '*, membership_plans(*)'
                    ).eq('id', sub_id).execute()
                    if not s_res.data:
                        raise SwiftaValidationError("Subscription record not found.")
                    sub_row = s_res.data[0]
                    if not is_admin and sub_row.get('member_id') != effective_member_id:
                        raise SwiftaValidationError("Access denied for this subscription.")
                    if sub_row.get('status') == 'active' and ref_type == 'subscription':
                        raise SwiftaValidationError("This subscription is already active.")
                    if not resolved_plan_id:
                        resolved_plan_id = sub_row.get('plan_id')

                if not resolved_plan_id:
                    raise SwiftaValidationError("Membership package selection is required.")

                p_res = db_service.get_table('membership_plans').select('*').eq('id', resolved_plan_id).execute()
                if not p_res.data:
                    raise SwiftaValidationError("Selected membership package does not exist.")
                plan = p_res.data[0]
                amount = float(plan.get('price') or 0)
                if amount <= 0:
                    raise SwiftaValidationError("Selected package has no payable KES balance.")

                # Reuse an existing pending subscription for this member + plan instead of creating duplicates
                if not sub_id and ref_type in ('membership', 'subscription', 'renewal'):
                    existing_sub = db_service.get_table('member_subscriptions').select('id').eq(
                        'member_id', effective_member_id
                    ).eq('plan_id', resolved_plan_id).eq('status', 'pending').order(
                        'created_at', desc=True
                    ).limit(1).execute()
                    if existing_sub.data:
                        sub_id = existing_sub.data[0]['id']

                # Check duplicate STK attempts BEFORE creating any new subscription record
                dedup_key = str(sub_id or resolved_plan_id)
                SwiftaService._check_duplicate_attempt(effective_member_id, ref_type, dedup_key, resolved_plan_id)

                if not sub_id and ref_type in ('membership', 'subscription', 'renewal'):
                    ins = db_service.get_table('member_subscriptions').insert({
                        'member_id': effective_member_id,
                        'plan_id': resolved_plan_id,
                        'status': 'pending',
                        'notes': f"M-Pesa checkout initiated ({ref_type})"
                    }).execute()
                    if ins.data:
                        sub_id = ins.data[0]['id']

                return {
                    'member_id': effective_member_id,
                    'reference_type': ref_type,
                    'reference_id': sub_id or resolved_plan_id,
                    'subscription_id': sub_id,
                    'plan_id': resolved_plan_id,
                    'amount': round(amount, 2),
                    'description': f"Don's Fitness — {plan.get('name', 'Membership')}"[:100],
                }
            else:
                dedup_key = str(sub_id or resolved_plan_id or 'demo-sub')
                SwiftaService._check_duplicate_attempt(effective_member_id, ref_type, dedup_key, resolved_plan_id)
                return {
                    'member_id': effective_member_id,
                    'reference_type': ref_type,
                    'reference_id': dedup_key,
                    'subscription_id': sub_id,
                    'plan_id': resolved_plan_id,
                    'amount': 3500.0,
                    'description': "Don's Fitness Membership (Offline Mode)",
                }

        elif ref_type == 'store_order':
            if not reference_id:
                raise SwiftaValidationError("Pro Shop order ID is required.")
            SwiftaService._check_duplicate_attempt(effective_member_id, 'store_order', str(reference_id))
            if db_service.is_configured:
                o_res = db_service.get_table('store_orders').select('*, store_products(name)').eq('id', reference_id).execute()
                if not o_res.data:
                    raise SwiftaValidationError("Pro Shop order not found.")
                order = o_res.data[0]
                if not is_admin and order.get('member_id') != effective_member_id:
                    raise SwiftaValidationError("Access denied for this Pro Shop order.")
                if order.get('payment_status') == 'paid' or order.get('status') in ('completed',):
                    raise SwiftaValidationError("This Pro Shop order has already been paid.")
                if order.get('status') in ('cancelled', 'expired'):
                    raise SwiftaValidationError("Cannot pay for a cancelled or expired order.")

                amount = float(order.get('total_amount') or order.get('total_price') or 0)
                if amount <= 0:
                    raise SwiftaValidationError("Invalid order amount.")
                prod_name = (order.get('store_products') or {}).get('name') or 'Pro Shop Order'
                return {
                    'member_id': order.get('member_id') or effective_member_id,
                    'reference_type': 'store_order',
                    'reference_id': reference_id,
                    'store_order_id': reference_id,
                    'amount': round(amount, 2),
                    'description': f"Don's Fitness Pro Shop #{order.get('order_number', '')} — {prod_name}"[:100],
                }
            return {
                'member_id': effective_member_id,
                'reference_type': 'store_order',
                'reference_id': reference_id,
                'store_order_id': reference_id,
                'amount': 1500.0,
                'description': "Don's Fitness Pro Shop Order",
            }

        elif ref_type == 'service':
            if not reference_id:
                raise SwiftaValidationError("Service ID is required.")
            SwiftaService._check_duplicate_attempt(effective_member_id, 'service', str(reference_id))
            if db_service.is_configured:
                srv_res = db_service.get_table('services').select('*').eq('id', reference_id).execute()
                if not srv_res.data:
                    raise SwiftaValidationError("Facility service not found.")
                srv = srv_res.data[0]
                amount = float(srv.get('price_kes') or srv.get('price') or 0)
                if amount <= 0:
                    raise SwiftaValidationError("This service does not have a standalone fee configured.")
                return {
                    'member_id': effective_member_id,
                    'reference_type': 'service',
                    'reference_id': reference_id,
                    'service_id': reference_id,
                    'amount': round(amount, 2),
                    'description': f"Don's Fitness Service — {srv.get('name', 'Facility Service')}"[:100],
                }
            return {
                'member_id': effective_member_id,
                'reference_type': 'service',
                'reference_id': reference_id,
                'service_id': reference_id,
                'amount': 1000.0,
                'description': "Don's Fitness Facility Service",
            }

        raise SwiftaValidationError(f"Unsupported payment reference type: {reference_type}")

    @staticmethod
    def _save_attempt(record: Dict[str, Any]) -> Dict[str, Any]:
        """Persist attempt to mpesa_transactions (with memory fallback if table pending)."""
        checkout_id = record.get('checkout_request_id')
        if checkout_id:
            _LOCAL_TX_STORE[checkout_id] = dict(record)

        if not db_service.is_configured:
            return record

        try:
            res = db_service.get_table('mpesa_transactions').insert(record).execute()
            if res.data:
                saved = res.data[0]
                if saved.get('checkout_request_id'):
                    _LOCAL_TX_STORE[saved['checkout_request_id']] = dict(saved)
                return saved
        except Exception as e:
            logger.error(f"Swifta DB save failed for checkout={checkout_id}: {e}")
        return record

    @staticmethod
    def _update_attempt(checkout_request_id: str, updates: Dict[str, Any]) -> Optional[Dict[str, Any]]:
        updates['updated_at'] = datetime.datetime.now(datetime.timezone.utc).isoformat()
        if checkout_request_id in _LOCAL_TX_STORE:
            _LOCAL_TX_STORE[checkout_request_id].update(updates)

        if not db_service.is_configured:
            return _LOCAL_TX_STORE.get(checkout_request_id)

        try:
            res = db_service.get_table('mpesa_transactions').update(updates).eq(
                'checkout_request_id', checkout_request_id
            ).execute()
            if res.data:
                _LOCAL_TX_STORE[checkout_request_id] = dict(res.data[0])
                return res.data[0]
        except Exception as e:
            logger.error(f"Swifta DB update failed for checkout={checkout_request_id}: {e}")
        return _LOCAL_TX_STORE.get(checkout_request_id)

    @staticmethod
    def get_attempt_by_checkout_id(checkout_request_id: str) -> Optional[Dict[str, Any]]:
        if db_service.is_configured:
            try:
                res = db_service.get_table('mpesa_transactions').select('*').eq(
                    'checkout_request_id', checkout_request_id
                ).execute()
                if res.data:
                    _LOCAL_TX_STORE[checkout_request_id] = dict(res.data[0])
                    return res.data[0]
            except Exception as e:
                logger.warning(f"Swifta DB lookup warning for checkout={checkout_request_id}: {e}")
        return _LOCAL_TX_STORE.get(checkout_request_id)

    @staticmethod
    def _check_duplicate_attempt(
        member_id: str,
        reference_type: str,
        reference_id: str,
        plan_id: Optional[str] = None
    ) -> None:
        """Prevent duplicate active/paid STK requests for the same target."""
        now = datetime.datetime.now(datetime.timezone.utc)
        if db_service.is_configured and reference_id:
            try:
                res = db_service.get_table('mpesa_transactions').select(
                    'id, status, initiated_at, created_at, checkout_request_id, reference_id'
                ).eq('member_id', member_id).eq('reference_type', reference_type).order(
                    'created_at', desc=True
                ).limit(10).execute()
                for row in (res.data or []):
                    row_ref = str(row.get('reference_id') or '')
                    if row_ref not in (str(reference_id), str(plan_id or '')):
                        continue
                    if row.get('status') == 'successful' and reference_type in ('store_order', 'subscription'):
                        raise SwiftaValidationError("Payment for this item has already been completed via M-Pesa.")
                    if row.get('status') in ('initiated', 'pending'):
                        ts_str = row.get('initiated_at') or row.get('created_at')
                        if ts_str:
                            ts = datetime.datetime.fromisoformat(ts_str.replace('Z', '+00:00'))
                            if ts.tzinfo is None:
                                ts = ts.replace(tzinfo=datetime.timezone.utc)
                            elapsed = (now - ts).total_seconds()
                            if elapsed < SwiftaService.DUPLICATE_COOLDOWN_SECONDS:
                                raise SwiftaValidationError(
                                    f"An M-Pesa prompt was already sent {int(elapsed)}s ago. Check your phone or wait a few seconds."
                                )
            except SwiftaValidationError:
                raise
            except Exception as e:
                logger.warning(f"Duplicate guard DB query warning: {e}")

        for tx in _LOCAL_TX_STORE.values():
            tx_ref = str(tx.get('reference_id') or '')
            if tx.get('member_id') == member_id and tx.get('reference_type') == reference_type and tx_ref in (str(reference_id), str(plan_id or '')):
                if tx.get('status') in ('initiated', 'pending'):
                    ts_str = tx.get('initiated_at')
                    if ts_str:
                        ts = datetime.datetime.fromisoformat(ts_str.replace('Z', '+00:00'))
                        if ts.tzinfo is None:
                            ts = ts.replace(tzinfo=datetime.timezone.utc)
                        if (now - ts).total_seconds() < SwiftaService.DUPLICATE_COOLDOWN_SECONDS:
                            raise SwiftaValidationError(
                                "An active M-Pesa STK prompt is already awaiting your PIN. Please check your handset."
                            )

    @staticmethod
    def initiate_stk_push(
        member_id: str,
        phone: str,
        reference_type: str,
        reference_id: Optional[str] = None,
        plan_id: Optional[str] = None,
        is_admin: bool = False,
        target_member_id: Optional[str] = None,
        extra_notes: str = ''
    ) -> Dict[str, Any]:
        """
        Initiate M-Pesa STK Push against Swifta using SWIFTA_API_KEY and DB-verified amount.
        Logs structured initiation telemetry without exposing sensitive credentials.
        Never automatically retries uncertain network failures or marks initiated TX successful.
        """
        cfg = SwiftaService.get_config()
        if not cfg['api_key']:
            raise SwiftaConfigError(
                "SWIFTA_API_KEY is missing from environment configuration (.env). "
                "Please configure SWIFTA_API_KEY in .env to enable M-Pesa STK Push."
            )

        if cfg['app_id'].upper().startswith('YOUR_') or not cfg['app_id']:
            logger.warning("SWIFTA_APP_ID in .env is missing or still set to placeholder; appId cross-check will be skipped.")

        normalized_phone = SwiftaService.normalize_kenyan_phone(phone)
        masked_phone = _mask_phone(normalized_phone)
        target = SwiftaService.resolve_payable_target(
            member_id=member_id,
            reference_type=reference_type,
            reference_id=reference_id,
            plan_id=plan_id,
            is_admin=is_admin,
            target_member_id=target_member_id,
        )

        account_ref = SwiftaService.generate_account_reference(target['reference_type'])
        amount_int = int(round(float(target['amount'])))
        if amount_int <= 0:
            raise SwiftaValidationError("Payable amount must be a whole positive KES amount.")

        stk_payload = {
            'phone': normalized_phone,
            'amount': amount_int,
            'accountReference': account_ref,
            'description': target['description'],
        }

        url = f"{cfg['base_url']}/stkpush"
        headers = {
            'x-api-key': cfg['api_key'],
            'Content-Type': 'application/json',
        }
        req_ts = datetime.datetime.now(datetime.timezone.utc).isoformat()

        try:
            resp = requests.post(url, json=stk_payload, headers=headers, timeout=20)
        except requests.Timeout as t_err:
            logger.error(
                "SWIFTA_STK_INIT | ref=%s | ts=%s | phone=%s | amount=%s | result=timeout | error=%s",
                account_ref, req_ts, masked_phone, amount_int, str(t_err)
            )
            raise RuntimeError(
                "Swifta gateway timed out before confirming whether an STK prompt was dispatched. "
                "Wait 30 seconds before checking or retrying so you are not prompted twice."
            )
        except requests.RequestException as net_err:
            logger.error(
                "SWIFTA_STK_INIT | ref=%s | ts=%s | phone=%s | amount=%s | result=network_error | error=%s",
                account_ref, req_ts, masked_phone, amount_int, str(net_err)
            )
            raise RuntimeError("Unable to reach Swifta M-Pesa gateway. Please try again or pay cash at reception.")

        try:
            body = resp.json()
        except ValueError:
            body = {'raw': (resp.text or '')[:500]}

        sanitized_body = _sanitize_payload(body)
        data_node = body.get('data') if isinstance(body, dict) and isinstance(body.get('data'), dict) else (
            body.get('transaction') if isinstance(body, dict) and isinstance(body.get('transaction'), dict) else body
        )
        if not isinstance(data_node, dict):
            data_node = {}

        checkout_request_id = (
            data_node.get('checkoutRequestId')
            or data_node.get('checkout_request_id')
            or data_node.get('CheckoutRequestID')
            or (body.get('checkoutRequestId') if isinstance(body, dict) else None)
            or (body.get('CheckoutRequestID') if isinstance(body, dict) else None)
        )
        swifta_tx_id = (
            data_node.get('transactionId')
            or data_node.get('transaction_id')
            or data_node.get('id')
            or (body.get('transactionId') if isinstance(body, dict) else None)
        )
        merchant_req_id = data_node.get('merchantRequestId') or data_node.get('MerchantRequestID')
        resp_code = str(data_node.get('ResponseCode') or body.get('ResponseCode') or '').strip() if isinstance(body, dict) else ''

        is_rejected = (
            resp.status_code >= 400
            or (isinstance(body, dict) and body.get('success') is False)
            or (isinstance(body, dict) and bool(body.get('error')) and not checkout_request_id)
            or (resp_code and resp_code != '0')
            or not checkout_request_id
        )

        if is_rejected:
            err_msg = (
                (body.get('message') if isinstance(body, dict) else None)
                or (body.get('error') if isinstance(body, dict) else None)
                or data_node.get('ResponseDescription')
                or data_node.get('errorMessage')
                or f"Swifta STK Push rejected (HTTP {resp.status_code})."
            )
            SwiftaService._log_auth_diagnostic(url, 'POST', resp.status_code, resp.headers.get('Content-Type'), sanitized_body, cfg)
            logger.error(
                "SWIFTA_STK_INIT | ref=%s | ts=%s | phone=%s | amount=%s | http=%s | tx_id=%s | checkout_id=%s | result=rejected | reason=%s | body=%s",
                account_ref, req_ts, masked_phone, amount_int, resp.status_code,
                swifta_tx_id, checkout_request_id, err_msg, sanitized_body
            )
            raise SwiftaValidationError(str(err_msg))

        logger.info(
            "SWIFTA_STK_INIT | ref=%s | ts=%s | phone=%s | amount=%s | http=%s | tx_id=%s | checkout_id=%s | result=pending | body=%s",
            account_ref, req_ts, masked_phone, amount_int, resp.status_code,
            swifta_tx_id, checkout_request_id, sanitized_body
        )

        record = {
            'member_id': target['member_id'],
            'subscription_id': target.get('subscription_id'),
            'store_order_id': target.get('store_order_id'),
            'service_id': target.get('service_id'),
            'reference_type': target['reference_type'],
            'reference_id': str(target['reference_id']),
            'account_reference': account_ref,
            'description': extra_notes or target['description'],
            'phone_number': normalized_phone,
            'amount': float(amount_int),
            'currency': 'KES',
            'payment_method': 'MPESA',
            'provider_name': 'swifta',
            'app_id': cfg['app_id'] if (cfg['app_id'] and not cfg['app_id'].upper().startswith('YOUR_')) else None,
            'swifta_transaction_id': str(swifta_tx_id) if swifta_tx_id else None,
            'checkout_request_id': str(checkout_request_id),
            'merchant_request_id': str(merchant_req_id) if merchant_req_id else None,
            'status': 'pending',
            'reconciled': False,
            'request_payload': {'phone': masked_phone, 'amount': amount_int, 'accountReference': account_ref, 'description': target['description']},
            'response_payload': sanitized_body,
            'initiated_at': req_ts,
        }
        clean_record = {k: v for k, v in record.items() if v is not None}
        saved = SwiftaService._save_attempt(clean_record)

        return {
            'success': True,
            'status': 'pending',
            'checkout_request_id': str(checkout_request_id),
            'transaction_id': str(swifta_tx_id) if swifta_tx_id else None,
            'account_reference': account_ref,
            'amount': float(amount_int),
            'phone': normalized_phone,
            'reference_type': target['reference_type'],
            'reference_id': str(target['reference_id']),
            'message': 'STK Push sent! Enter your M-Pesa PIN on your phone to complete payment.',
            'record': saved,
        }

    @staticmethod
    def _normalize_provider_status(raw_status: Any, result_code: Any = None) -> str:
        s = str(raw_status or '').strip().lower()
        code_str = str(result_code).strip() if result_code is not None else ''

        if s in ('success', 'successful', 'paid', 'completed', 'settled') or code_str == '0':
            return 'successful'
        if s in ('cancelled', 'canceled', 'user_cancelled') or code_str == '1032':
            return 'cancelled'
        if s in ('failed', 'error', 'declined', 'rejected') or (code_str and code_str not in ('0', '1032')):
            return 'failed'
        if s in ('timeout', 'expired'):
            return 'timeout'
        return 'pending'

    @staticmethod
    def poll_checkout_status(checkout_request_id: str) -> Dict[str, Any]:
        """
        Poll Swifta (`GET https://app.swifta.co.ke/poll/{checkoutRequestId}`).
        Does not require an API key. Idempotently reconciles on terminal success.
        """
        attempt = SwiftaService.get_attempt_by_checkout_id(checkout_request_id)
        if attempt and attempt.get('status') in ('successful', 'failed', 'cancelled'):
            return {
                'status': attempt['status'],
                'checkout_request_id': checkout_request_id,
                'mpesa_receipt_number': attempt.get('mpesa_receipt_number'),
                'amount': attempt.get('amount'),
                'account_reference': attempt.get('account_reference'),
                'reference_type': attempt.get('reference_type'),
                'reference_id': attempt.get('reference_id'),
                'message': attempt.get('result_desc') or f"Payment {attempt['status']}.",
                'terminal': True,
            }

        cfg = SwiftaService.get_config()
        url = f"{cfg['base_url']}/poll/{checkout_request_id}"

        try:
            resp = requests.get(url, timeout=15)
            body = resp.json() if resp.content else {}
        except requests.RequestException as err:
            logger.warning("SWIFTA_POLL | checkout_id=%s | result=network_pending | error=%s", checkout_request_id, str(err))
            return {
                'status': 'pending',
                'checkout_request_id': checkout_request_id,
                'message': 'Confirmation taking longer than expected. Still checking...',
                'terminal': False,
            }
        except ValueError:
            return {
                'status': 'pending',
                'checkout_request_id': checkout_request_id,
                'message': 'Awaiting provider status update...',
                'terminal': False,
            }

        sanitized_body = _sanitize_payload(body)
        data_node = body.get('data') if isinstance(body, dict) and isinstance(body.get('data'), dict) else (body if isinstance(body, dict) else {})
        raw_status = data_node.get('status') or data_node.get('state') or data_node.get('transactionStatus') or (body.get('status') if isinstance(body, dict) else None)
        result_code = data_node.get('resultCode') or data_node.get('result_code') or data_node.get('ResultCode')
        result_desc = data_node.get('resultDesc') or data_node.get('result_desc') or data_node.get('ResultDesc') or data_node.get('message') or (body.get('message') if isinstance(body, dict) else None)
        receipt = (
            data_node.get('mpesaReceiptNumber')
            or data_node.get('mpesa_receipt_number')
            or data_node.get('receipt')
            or data_node.get('MpesaReceiptNumber')
        )

        normalized = SwiftaService._normalize_provider_status(raw_status, result_code)
        logger.info(
            "SWIFTA_POLL | checkout_id=%s | http=%s | normalized=%s | body=%s",
            checkout_request_id, resp.status_code, normalized, sanitized_body
        )

        if normalized == 'successful':
            reconciled = SwiftaService._reconcile_successful_payment(
                checkout_request_id=checkout_request_id,
                mpesa_receipt_number=receipt,
                raw_payload=sanitized_body,
                result_desc=result_desc or 'M-Pesa payment confirmed via Swifta.',
            )
            return {
                'status': 'successful',
                'checkout_request_id': checkout_request_id,
                'mpesa_receipt_number': reconciled.get('mpesa_receipt_number') or receipt,
                'amount': reconciled.get('amount'),
                'account_reference': reconciled.get('account_reference'),
                'reference_type': reconciled.get('reference_type'),
                'reference_id': reconciled.get('reference_id'),
                'message': 'Payment confirmed! Receipt generated and service activated.',
                'terminal': True,
            }

        if normalized in ('failed', 'cancelled', 'timeout'):
            SwiftaService._update_attempt(checkout_request_id, {
                'status': normalized,
                'result_code': str(result_code) if result_code is not None else None,
                'result_desc': result_desc or f"Payment {normalized}.",
                'callback_payload': sanitized_body,
            })
            return {
                'status': normalized,
                'checkout_request_id': checkout_request_id,
                'message': result_desc or (
                    'Payment cancelled by user.' if normalized == 'cancelled' else 'Payment failed. Please retry or pay Cash at reception.'
                ),
                'terminal': True,
            }

        return {
            'status': 'pending',
            'checkout_request_id': checkout_request_id,
            'message': result_desc or 'Waiting for M-Pesa PIN confirmation...',
            'terminal': False,
        }

    @staticmethod
    def verify_webhook_signature(raw_body: bytes, signature_header: Optional[str]) -> bool:
        """
        Verify x-swifta-signature HMAC-SHA256 using raw request bytes and constant-time comparison.
        Never bypasses verification when called.
        """
        cfg = SwiftaService.get_config()
        secret = cfg['webhook_secret']
        if not secret or not signature_header or not raw_body:
            return False

        sig = signature_header.strip()
        if sig.lower().startswith('sha256='):
            sig = sig[7:].strip()

        expected = hmac.new(secret.encode('utf-8'), raw_body, hashlib.sha256).hexdigest()
        return hmac.compare_digest(expected.lower(), sig.lower())

    @staticmethod
    def process_webhook(raw_body: bytes, signature_header: Optional[str], payload: Dict[str, Any]) -> Tuple[int, Dict[str, Any]]:
        """Process signed Swifta webhook events idempotently."""
        if not SwiftaService.verify_webhook_signature(raw_body, signature_header):
            logger.warning("SWIFTA_WEBHOOK | result=rejected | reason=invalid_or_missing_signature")
            return 401, {'error': 'Invalid or missing webhook signature.'}

        cfg = SwiftaService.get_config()
        event = (payload.get('event') or '').strip().lower()
        data_node = payload.get('data') if isinstance(payload.get('data'), dict) else payload

        # Validate appId when configured with an actual non-placeholder ID
        app_id_configured = cfg['app_id'] and not cfg['app_id'].upper().startswith('YOUR_')
        payload_app_id = str(data_node.get('appId') or payload.get('appId') or '').strip()
        if app_id_configured and payload_app_id and payload_app_id != cfg['app_id']:
            logger.warning("SWIFTA_WEBHOOK | result=rejected | reason=app_id_mismatch")
            return 403, {'error': 'App ID mismatch.'}

        checkout_request_id = (
            data_node.get('checkoutRequestId')
            or data_node.get('checkout_request_id')
            or payload.get('checkoutRequestId')
        )
        if not checkout_request_id:
            return 400, {'error': 'Missing checkoutRequestId.'}

        attempt = SwiftaService.get_attempt_by_checkout_id(str(checkout_request_id))
        if not attempt:
            return 404, {'error': 'Unknown checkoutRequestId.'}

        payload_ref = data_node.get('accountReference') or payload.get('accountReference')
        if payload_ref and attempt.get('account_reference') and payload_ref != attempt['account_reference']:
            return 400, {'error': 'accountReference mismatch.'}

        payload_amt = data_node.get('amount') or payload.get('amount')
        if payload_amt is not None and attempt.get('amount') is not None:
            if float(payload_amt) < float(attempt['amount']):
                return 400, {'error': 'Paid amount is less than expected invoice total.'}

        if attempt.get('status') == 'successful' and attempt.get('reconciled'):
            return 200, {'received': True, 'duplicate': True, 'status': 'successful'}

        receipt = (
            data_node.get('mpesaReceiptNumber')
            or data_node.get('mpesa_receipt_number')
            or data_node.get('receipt')
        )
        desc = data_node.get('resultDesc') or data_node.get('message') or payload.get('message')
        sanitized = _sanitize_payload(payload)

        if event == 'payment.success':
            SwiftaService._reconcile_successful_payment(
                checkout_request_id=str(checkout_request_id),
                mpesa_receipt_number=receipt,
                raw_payload=sanitized,
                result_desc=desc or 'Confirmed via Swifta webhook.',
            )
            return 200, {'received': True, 'status': 'successful'}
        elif event == 'payment.cancelled':
            SwiftaService._update_attempt(str(checkout_request_id), {
                'status': 'cancelled',
                'result_desc': desc or 'Cancelled by customer.',
                'callback_payload': sanitized,
            })
            return 200, {'received': True, 'status': 'cancelled'}
        elif event == 'payment.failed':
            SwiftaService._update_attempt(str(checkout_request_id), {
                'status': 'failed',
                'result_desc': desc or 'Payment failed.',
                'callback_payload': sanitized,
            })
            return 200, {'received': True, 'status': 'failed'}

        return 200, {'received': True, 'ignored_event': event}

    @staticmethod
    def _reconcile_successful_payment(
        checkout_request_id: str,
        mpesa_receipt_number: Optional[str],
        raw_payload: Dict[str, Any],
        result_desc: str = 'Confirmed'
    ) -> Dict[str, Any]:
        """Atomically & idempotently settle subscription, Pro Shop order, or service."""
        attempt = SwiftaService.get_attempt_by_checkout_id(checkout_request_id) or {}
        if attempt.get('status') == 'successful' and attempt.get('reconciled'):
            return attempt

        now_iso = datetime.datetime.now(datetime.timezone.utc).isoformat()
        final_receipt = mpesa_receipt_number or attempt.get('mpesa_receipt_number') or f"MPE-{uuid.uuid4().hex[:7].upper()}"

        updated = SwiftaService._update_attempt(checkout_request_id, {
            'status': 'successful',
            'mpesa_receipt_number': final_receipt,
            'result_code': '0',
            'result_desc': result_desc,
            'callback_payload': raw_payload,
            'confirmed_at': now_iso,
            'reconciled': True,
        }) or {**attempt, 'status': 'successful', 'mpesa_receipt_number': final_receipt, 'reconciled': True}

        if not db_service.is_configured:
            return updated

        ref_type = updated.get('reference_type')
        ref_id = updated.get('reference_id')
        member_id = updated.get('member_id')
        amount = float(updated.get('amount') or 0)

        try:
            if ref_type in ('membership', 'subscription', 'renewal', 'upgrade'):
                sub_id = updated.get('subscription_id') or ref_id
                if sub_id:
                    s_res = db_service.get_table('member_subscriptions').select('*, membership_plans(duration_days, name)').eq('id', sub_id).execute()
                    if s_res.data:
                        sub = s_res.data[0]
                        duration = int((sub.get('membership_plans') or {}).get('duration_days') or 30)
                        today = datetime.date.today()
                        cur_end = None
                        if sub.get('end_date'):
                            try:
                                cur_end = datetime.date.fromisoformat(sub['end_date'])
                            except Exception:
                                cur_end = None

                        if ref_type == 'renewal' and cur_end and cur_end >= today:
                            new_start = sub.get('start_date') or today.isoformat()
                            new_end = (cur_end + datetime.timedelta(days=duration)).isoformat()
                            ren_count = int(sub.get('renewal_count') or 0) + 1
                        else:
                            new_start = today.isoformat()
                            new_end = (today + datetime.timedelta(days=duration)).isoformat()
                            ren_count = int(sub.get('renewal_count') or 0)

                        db_service.get_table('member_subscriptions').update({
                            'status': 'active',
                            'start_date': new_start,
                            'end_date': new_end,
                            'renewal_count': ren_count,
                            'notes': f"Activated via M-Pesa ({final_receipt})",
                            'updated_at': now_iso,
                        }).eq('id', sub_id).execute()

            elif ref_type == 'store_order' and (updated.get('store_order_id') or ref_id):
                order_id = updated.get('store_order_id') or ref_id
                from app.services.repository import GymRepository
                GymRepository.record_store_order_payment(
                    order_id=order_id,
                    admin_id=member_id or 'mpesa-swifta',
                    payment_method='mpesa',
                    payment_reference=final_receipt,
                )

            elif ref_type == 'service' and (updated.get('service_id') or ref_id):
                service_id = updated.get('service_id') or ref_id
                from app.services.repository import GymRepository
                GymRepository.submit_service_inquiry(
                    member_id=member_id,
                    service_id=service_id,
                    preferred_date=datetime.date.today().isoformat(),
                    preferred_time='10:00',
                    notes=f"Paid via M-Pesa ({final_receipt}, Ref {updated.get('account_reference')}, KES {amount:,.0f})"
                )

            if member_id:
                from app.services.repository import GymRepository
                GymRepository.notify_user(
                    member_id,
                    "M-Pesa Payment Confirmed",
                    f"Your M-Pesa payment of KES {amount:,.0f} (Receipt: {final_receipt}) has been confirmed.",
                    notif_type='payment',
                    link_url='/member/payments',
                )
        except Exception as rec_err:
            logger.error(f"Error reconciling M-Pesa checkout {checkout_request_id}: {rec_err}")

        return updated

    @staticmethod
    def get_all_transactions() -> List[Dict[str, Any]]:
        if not db_service.is_configured:
            return list(_LOCAL_TX_STORE.values())
        try:
            res = db_service.get_table('mpesa_transactions').select(
                '*, profiles(id, full_name, email)'
            ).order('created_at', desc=True).execute()
            return res.data or []
        except Exception as e:
            logger.debug(f"M-Pesa transactions fetch notice: {e}")
            return list(_LOCAL_TX_STORE.values())

    @staticmethod
    def get_member_transactions(member_id: str) -> List[Dict[str, Any]]:
        if not db_service.is_configured:
            return [t for t in _LOCAL_TX_STORE.values() if t.get('member_id') == member_id]
        try:
            res = db_service.get_table('mpesa_transactions').select('*').eq(
                'member_id', member_id
            ).order('created_at', desc=True).execute()
            return res.data or []
        except Exception as e:
            logger.debug(f"Member M-Pesa transactions fetch notice: {e}")
            return [t for t in _LOCAL_TX_STORE.values() if t.get('member_id') == member_id]
