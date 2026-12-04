"""
Don's Fitness — Swifta M-Pesa API & Webhook Blueprint
Provides:
  - POST /api/payments/mpesa/initiate
  - GET  /api/payments/mpesa/status/<checkout_request_id>
  - POST /webhooks/swifta
"""

from flask import Blueprint, request, jsonify, session
from app.services.swifta_service import SwiftaService, SwiftaConfigError, SwiftaValidationError
from app.services.audit_service import log_audit

payments_bp = Blueprint('payments', __name__)


@payments_bp.route('/api/payments/mpesa/initiate', methods=['POST'])
def initiate_mpesa():
    user = session.get('user')
    if not user:
        return jsonify({'success': False, 'error': 'Authentication required. Please log in.'}), 401

    data = request.get_json(silent=True) or request.form or {}
    phone = (data.get('phone') or user.get('phone') or '').strip()
    reference_type = (data.get('reference_type') or 'membership').strip()
    reference_id = data.get('reference_id') or None
    plan_id = data.get('plan_id') or None
    target_member_id = data.get('member_id') or None
    notes = (data.get('notes') or '').strip()
    is_admin = user.get('role') == 'admin'

    try:
        result = SwiftaService.initiate_stk_push(
            member_id=user['id'],
            phone=phone,
            reference_type=reference_type,
            reference_id=reference_id,
            plan_id=plan_id,
            is_admin=is_admin,
            target_member_id=target_member_id,
            extra_notes=notes,
        )
        log_audit(
            user['id'],
            user.get('role', 'member'),
            'MPESA_STK_INITIATED',
            'mpesa_transactions',
            result.get('checkout_request_id'),
            {
                'reference_type': result.get('reference_type'),
                'reference_id': result.get('reference_id'),
                'amount': result.get('amount'),
                'account_reference': result.get('account_reference'),
            },
        )
        return jsonify({
            'success': True,
            'status': result['status'],
            'checkout_request_id': result['checkout_request_id'],
            'transaction_id': result.get('transaction_id'),
            'account_reference': result['account_reference'],
            'amount': result['amount'],
            'phone': result['phone'],
            'message': result['message'],
        }), 200
    except SwiftaConfigError as cfg_err:
        return jsonify({'success': False, 'status': 'unconfigured', 'error': str(cfg_err)}), 503
    except SwiftaValidationError as val_err:
        return jsonify({'success': False, 'status': 'validation_error', 'error': str(val_err)}), 400
    except Exception as err:
        return jsonify({'success': False, 'status': 'error', 'error': str(err)}), 502


@payments_bp.route('/api/payments/mpesa/status/<checkout_request_id>', methods=['GET'])
def poll_mpesa_status(checkout_request_id):
    user = session.get('user')
    if not user:
        return jsonify({'success': False, 'error': 'Authentication required.'}), 401

    attempt = SwiftaService.get_attempt_by_checkout_id(checkout_request_id)
    if attempt and user.get('role') != 'admin' and attempt.get('member_id') != user.get('id'):
        return jsonify({'success': False, 'error': 'Access denied for this payment reference.'}), 403

    status_info = SwiftaService.poll_checkout_status(checkout_request_id)
    return jsonify({'success': True, **status_info}), 200


@payments_bp.route('/webhooks/swifta', methods=['POST'])
def swifta_webhook():
    """
    Signed webhook endpoint for Swifta payment callbacks (`payment.success`, `payment.failed`, `payment.cancelled`).
    Reads exact raw request bytes for HMAC-SHA256 verification against `x-swifta-signature`.
    """
    raw_body = request.get_data()
    sig_header = request.headers.get('x-swifta-signature') or request.headers.get('X-Swifta-Signature')
    payload = request.get_json(silent=True) or {}

    code, response_body = SwiftaService.process_webhook(raw_body, sig_header, payload)
    return jsonify(response_body), code
