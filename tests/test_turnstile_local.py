import os
import unittest
from unittest.mock import patch
from dotenv import load_dotenv

load_dotenv()

from app import create_app
from app.services.turnstile import (
    verify_turnstile_token,
    TurnstileVerificationResult,
    MAX_TOKEN_LENGTH,
    SITEVERIFY_URL
)

class TurnstileLocalDevelopmentTestCase(unittest.TestCase):
    """
    Test suite for Cloudflare Turnstile bot protection integration in local development.
    Validates:
    1. Proper loading of Cloudflare test credentials from local .env.
    2. Correct rendering of interactive widget and official Cloudflare API script in login.html.
    3. Fails-closed behavior when response token is missing, blank, or malformed.
    4. Successful server-side verification using Cloudflare Siteverify.
    5. Failed verification blocking authentication.
    6. Seamless pass-through to existing Supabase authentication on successful verification.
    """

    @classmethod
    def setUpClass(cls):
        cls.app = create_app()
        cls.app.config['TESTING'] = True
        cls.app.config['WTF_CSRF_ENABLED'] = False
        cls.client = cls.app.test_client()

    def test_01_environment_credentials_configured(self):
        """Verify that local development testing keys are configured."""
        site_key = os.getenv('TURNSTILE_SITE_KEY', '').strip()
        secret_key = os.getenv('TURNSTILE_SECRET_KEY', '').strip()

        self.assertEqual(site_key, '3x00000000000000000000FF', "TURNSTILE_SITE_KEY must match Cloudflare interactive test site key.")
        self.assertEqual(secret_key, '1x0000000000000000000000000000000AA', "TURNSTILE_SECRET_KEY must match Cloudflare test secret key.")

    def test_02_login_page_renders_widget_and_script(self):
        """Verify login page includes official Cloudflare API script and widget container with site key."""
        response = self.client.get('/login')
        self.assertEqual(response.status_code, 200)
        html = response.data.decode('utf-8')

        # Official Cloudflare API script
        self.assertIn('https://challenges.cloudflare.com/turnstile/v0/api.js', html)

        # Widget container with exact test site key
        self.assertIn('class="cf-turnstile"', html)
        self.assertIn('data-sitekey="3x00000000000000000000FF"', html)
        self.assertIn('data-action="login"', html)
        self.assertIn('data-retry="auto"', html)

    def test_03_missing_token_blocks_login(self):
        """Submitting login without cf-turnstile-response must fail with 400 and human verification notice."""
        response = self.client.post('/login', data={
            'email': 'athlete@strakly.com',
            'password': 'AnyPassword123!'
        })
        self.assertEqual(response.status_code, 400)
        html = response.data.decode('utf-8')
        self.assertIn('Please complete the human verification before signing in.', html)

    def test_04_empty_or_whitespace_token_blocks_login(self):
        """Submitting an empty or whitespace-only token must fail closed."""
        result = verify_turnstile_token('   ')
        self.assertFalse(result.success)
        self.assertEqual(result.error_message, 'Please complete the human verification before signing in.')

    def test_05_oversized_token_rejected(self):
        """Tokens exceeding MAX_TOKEN_LENGTH (2048) must fail closed."""
        oversized = 'A' * (MAX_TOKEN_LENGTH + 1)
        result = verify_turnstile_token(oversized)
        self.assertFalse(result.success)
        self.assertIn('Human verification failed', result.error_message)

    def test_06_successful_siteverify_validation(self):
        """Validating a test token with the official Cloudflare test secret succeeds."""
        result = verify_turnstile_token('XXXX.DUMMY.TEST.TOKEN.XXXX', remote_ip='127.0.0.1')
        self.assertTrue(result.success)
        self.assertIsNone(result.error_message)

    def test_07_failed_siteverify_blocks_authentication(self):
        """When Cloudflare rejects the verification, verify_turnstile_token must return failure."""
        with patch('requests.post') as mock_post:
            mock_post.return_value.status_code = 200
            mock_post.return_value.json.return_value = {
                'success': False,
                'error-codes': ['invalid-input-response']
            }
            result = verify_turnstile_token('rejected_token', remote_ip='127.0.0.1')
            self.assertFalse(result.success)
            self.assertEqual(result.error_message, 'Human verification failed. Please try again.')

    def test_08_failed_turnstile_login_blocks_and_allows_retry(self):
        """A failed verification blocks authentication and renders the login form with retry ability."""
        with patch('app.routes.public.verify_turnstile_token') as mock_verify:
            mock_verify.return_value = TurnstileVerificationResult(
                success=False,
                error_message='Human verification failed. Please try again.'
            )
            response = self.client.post('/login', data={
                'email': 'athlete@strakly.com',
                'password': 'AnyPassword123!',
                'cf-turnstile-response': 'bad_token'
            })
            self.assertEqual(response.status_code, 400)
            html = response.data.decode('utf-8')
            self.assertIn('Human verification failed. Please try again.', html)
            # Confirms the widget is present so the user can retry
            self.assertIn('class="cf-turnstile"', html)

    def test_09_successful_turnstile_proceeds_to_auth(self):
        """Successful verification allows existing authentication flow to execute normally."""
        response = self.client.post('/login', data={
            'email': 'nonexistent_test_user@strakly.com',
            'password': 'WrongPassword!',
            'cf-turnstile-response': 'valid_test_token'
        })
        # Passes Turnstile and reaches auth logic (which flashes authentication failure)
        html = response.data.decode('utf-8')
        self.assertNotIn('Please complete the human verification', html)
        self.assertTrue(
            'Authentication failed' in html or 'Invalid login credentials' in html or 'User profile record not found' in html
        )

if __name__ == '__main__':
    unittest.main()
