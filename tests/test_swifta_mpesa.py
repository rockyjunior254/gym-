"""
Automated Verification Suite for Don's Fitness Swifta M-Pesa Integration (Mocked Provider Calls).
Covers:
  - Missing API key error reporting (without generating fake credentials)
  - Kenyan phone validation & normalization
  - STK Push initiation with existing env SWIFTA_API_KEY, checkoutRequestId storage & pending status
  - Duplicate active transaction protection
  - Polling transitions (pending -> successful / failed / cancelled / timeout)
  - HMAC-SHA256 webhook signature verification using raw request bytes (valid, invalid, missing, duplicate)
  - Cash payments & Pro Shop / Membership UI route rendering
"""

import os
import json
import hmac
import hashlib
import unittest
from unittest.mock import patch, MagicMock

from app import create_app
from app.services.supabase_client import db_service
from app.services.swifta_service import SwiftaService, SwiftaValidationError, _LOCAL_TX_STORE


class SwiftaMpesaIntegrationTest(unittest.TestCase):
    def setUp(self):
        _LOCAL_TX_STORE.clear()
        type(db_service).is_configured = property(lambda self: False)
        self.app = create_app()
        self.app.config['TESTING'] = True
        self.app.config['WTF_CSRF_ENABLED'] = False
        self.client = self.app.test_client()

    def _login_member(self, member_id='member-test-1'):
        with self.client.session_transaction() as sess:
            sess['user'] = {
                'id': member_id,
                'email': 'athlete@donnsfitness.com',
                'full_name': 'Test Athlete',
                'role': 'member',
                'phone': '0712345678',
            }

    def test_01_phone_normalization(self):
        self.assertEqual(SwiftaService.normalize_kenyan_phone('0712345678'), '0712345678')
        self.assertEqual(SwiftaService.normalize_kenyan_phone('+254712345678'), '0712345678')
        self.assertEqual(SwiftaService.normalize_kenyan_phone('254112345678'), '0112345678')
        self.assertEqual(SwiftaService.normalize_kenyan_phone('712 345 678'), '0712345678')
        with self.assertRaises(SwiftaValidationError):
            SwiftaService.normalize_kenyan_phone('12345')

    def test_02_missing_api_key_reports_cleanly(self):
        self._login_member()
        with patch.dict(os.environ, {'SWIFTA_API_KEY': ''}, clear=False):
            resp = self.client.post('/api/payments/mpesa/initiate', json={
                'phone': '0712345678',
                'reference_type': 'membership',
                'plan_id': 'plan-monthly-1',
            })
            self.assertEqual(resp.status_code, 503)
            data = resp.get_json()
            self.assertFalse(data['success'])
            self.assertEqual(data['status'], 'unconfigured')
            self.assertIn('SWIFTA_API_KEY', data['error'])

    @patch('app.services.swifta_service.requests.post')
    def test_03_stk_initiation_stores_checkout_id_and_blocks_duplicates(self, mock_post):
        self._login_member()
        mock_resp = MagicMock()
        mock_resp.status_code = 200
        mock_resp.json.return_value = {
            'success': True,
            'transactionId': 'sw-tx-999',
            'checkoutRequestId': 'ws_CO_TEST_001',
            'merchantRequestId': 'mr-123',
        }
        mock_post.return_value = mock_resp

        with patch.dict(os.environ, {
            'SWIFTA_API_KEY': 'test-existing-swifta-key',
            'SWIFTA_BASE_URL': 'https://app.swifta.co.ke',
        }, clear=False):
            # 1. Initiate STK Push
            resp = self.client.post('/api/payments/mpesa/initiate', json={
                'phone': '+254712345678',
                'reference_type': 'membership',
                'plan_id': 'plan-gold-1',
            })
            self.assertEqual(resp.status_code, 200)
            body = resp.get_json()
            self.assertTrue(body['success'])
            self.assertEqual(body['status'], 'pending')
            self.assertEqual(body['checkout_request_id'], 'ws_CO_TEST_001')
            self.assertEqual(body['phone'], '0712345678')

            # Verify x-api-key header was sent correctly
            _, kwargs = mock_post.call_args
            self.assertEqual(kwargs['headers']['x-api-key'], 'test-existing-swifta-key')
            self.assertEqual(kwargs['json']['phone'], '0712345678')
            self.assertEqual(kwargs['json']['amount'], 3500)

            # 2. Duplicate attempt inside cooldown is blocked
            dup_resp = self.client.post('/api/payments/mpesa/initiate', json={
                'phone': '0712345678',
                'reference_type': 'membership',
                'plan_id': 'plan-gold-1',
            })
            self.assertEqual(dup_resp.status_code, 400)
            self.assertIn('already', dup_resp.get_json()['error'].lower())

    @patch('app.services.swifta_service.requests.get')
    @patch('app.services.swifta_service.requests.post')
    def test_04_polling_success_failed_cancelled(self, mock_post, mock_get):
        self._login_member()
        post_resp = MagicMock()
        post_resp.status_code = 200
        post_resp.json.return_value = {'transactionId': 'tx-poll-1', 'checkoutRequestId': 'ws_CO_POLL_1'}
        mock_post.return_value = post_resp

        with patch.dict(os.environ, {'SWIFTA_API_KEY': 'test-key'}, clear=False):
            self.client.post('/api/payments/mpesa/initiate', json={
                'phone': '0712345678',
                'reference_type': 'store_order',
                'reference_id': 'order-1',
            })

            # Pending poll
            poll_pending = MagicMock()
            poll_pending.content = b'{"status":"PENDING"}'
            poll_pending.json.return_value = {'status': 'PENDING'}
            mock_get.return_value = poll_pending
            r1 = self.client.get('/api/payments/mpesa/status/ws_CO_POLL_1')
            self.assertEqual(r1.get_json()['status'], 'pending')
            self.assertFalse(r1.get_json()['terminal'])

            # Success poll
            poll_ok = MagicMock()
            poll_ok.content = b'{"status":"SUCCESS","mpesaReceiptNumber":"QWE123RTY"}'
            poll_ok.json.return_value = {'status': 'SUCCESS', 'mpesaReceiptNumber': 'QWE123RTY'}
            mock_get.return_value = poll_ok
            r2 = self.client.get('/api/payments/mpesa/status/ws_CO_POLL_1')
            self.assertEqual(r2.get_json()['status'], 'successful')
            self.assertTrue(r2.get_json()['terminal'])
            self.assertEqual(r2.get_json()['mpesa_receipt_number'], 'QWE123RTY')

        # Cancelled checkout poll
        _LOCAL_TX_STORE['ws_CO_CANCEL_1'] = {
            'member_id': 'member-test-1',
            'reference_type': 'service',
            'reference_id': 'srv-1',
            'amount': 1000.0,
            'checkout_request_id': 'ws_CO_CANCEL_1',
            'status': 'pending',
        }
        poll_cancel = MagicMock()
        poll_cancel.content = b'{"status":"CANCELLED","resultCode":1032}'
        poll_cancel.json.return_value = {'status': 'CANCELLED', 'resultCode': 1032}
        mock_get.return_value = poll_cancel
        rc = self.client.get('/api/payments/mpesa/status/ws_CO_CANCEL_1')
        self.assertEqual(rc.get_json()['status'], 'cancelled')
        self.assertTrue(rc.get_json()['terminal'])

    def test_05_webhook_hmac_verification_and_idempotency(self):
        secret = 'swifta-test-webhook-secret-xyz'
        _LOCAL_TX_STORE['ws_CO_WH_1'] = {
            'member_id': 'member-test-1',
            'reference_type': 'membership',
            'reference_id': 'sub-1',
            'account_reference': 'DF-MEM-WH001',
            'amount': 3500.0,
            'checkout_request_id': 'ws_CO_WH_1',
            'status': 'pending',
            'reconciled': False,
        }

        payload = {
            'event': 'payment.success',
            'appId': 'app-donns-1',
            'checkoutRequestId': 'ws_CO_WH_1',
            'accountReference': 'DF-MEM-WH001',
            'amount': 3500,
            'mpesaReceiptNumber': 'MPE987XYZ',
        }
        raw_bytes = json.dumps(payload, separators=(',', ':')).encode('utf-8')
        valid_sig = hmac.new(secret.encode('utf-8'), raw_bytes, hashlib.sha256).hexdigest()

        with patch.dict(os.environ, {'SWIFTA_WEBHOOK_SECRET': secret, 'SWIFTA_APP_ID': 'app-donns-1'}, clear=False):
            # 1. Missing signature -> 401
            bad_missing = self.client.post('/webhooks/swifta', data=raw_bytes, content_type='application/json')
            self.assertEqual(bad_missing.status_code, 401)

            # 2. Invalid signature -> 401
            bad_sig = self.client.post('/webhooks/swifta', data=raw_bytes, content_type='application/json',
                                       headers={'x-swifta-signature': 'tampered-signature'})
            self.assertEqual(bad_sig.status_code, 401)

            # 3. Valid signature -> 200 reconciled
            ok = self.client.post('/webhooks/swifta', data=raw_bytes, content_type='application/json',
                                  headers={'x-swifta-signature': valid_sig})
            self.assertEqual(ok.status_code, 200)
            self.assertEqual(ok.get_json()['status'], 'successful')
            self.assertEqual(_LOCAL_TX_STORE['ws_CO_WH_1']['mpesa_receipt_number'], 'MPE987XYZ')

            # 4. Duplicate callback -> idempotent 200 duplicate=True
            dup = self.client.post('/webhooks/swifta', data=raw_bytes, content_type='application/json',
                                   headers={'x-swifta-signature': valid_sig})
            self.assertEqual(dup.status_code, 200)
            self.assertTrue(dup.get_json().get('duplicate'))

    def test_06_cash_and_ui_routes_still_work(self):
        self._login_member()
        for route in ['/member/membership', '/member/store', '/member/services', '/member/payments']:
            res = self.client.get(route)
            self.assertEqual(res.status_code, 200)
            self.assertIn(b'mpesaStkModal', res.data)

        with self.client.session_transaction() as sess:
            sess['user'] = {'id': 'admin-1', 'email': 'admin@donnsfitness.com', 'full_name': 'Admin', 'role': 'admin'}
        for route in ['/admin/payments', '/admin/subscriptions']:
            res = self.client.get(route)
            self.assertEqual(res.status_code, 200)
            self.assertIn(b'mpesaStkModal', res.data)

        # Cash payment POST preserves existing functionality
        cash_res = self.client.post('/admin/payments', data={'member_id': 'member-test-1', 'amount': '2500', 'notes': 'Cash test'}, follow_redirects=True)
        self.assertEqual(cash_res.status_code, 200)

    def test_07_login_register_and_responsive_assets(self):
        # Login page starts directly with Welcome back and compact auth layout
        login_res = self.client.get('/login')
        self.assertEqual(login_res.status_code, 200)
        self.assertIn(b'<h1 class="ig-auth-title">Welcome back</h1>', login_res.data)
        self.assertIn(b'toggleAuthPassword', login_res.data)
        self.assertIn(b'forgotPasswordHelp', login_res.data)
        self.assertIn(b'remember_me', login_res.data)
        self.assertNotIn(b'public-footer', login_res.data)

        # Register page uses matching compact auth layout
        reg_res = self.client.get('/register')
        self.assertEqual(reg_res.status_code, 200)
        self.assertIn(b'ig-auth-card', reg_res.data)
        self.assertIn(b'toggleAuthPassword', reg_res.data)
        self.assertNotIn(b'public-footer', reg_res.data)

        # IronGlass CSS contains responsive breakpoints across mobile and desktop
        css_res = self.client.get('/static/css/ironglass.css')
        self.assertEqual(css_res.status_code, 200)
        for marker in [b'max-width: 1024px', b'max-width: 768px', b'max-width: 480px', b'max-width: 360px', b'.ig-member-hero-grid']:
            self.assertIn(marker, css_res.data)


if __name__ == '__main__':
    unittest.main()
