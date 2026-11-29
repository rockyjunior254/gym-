import os
import logging
from dotenv import load_dotenv

load_dotenv()

logger = logging.getLogger(__name__)

class SupabaseService:
    """
    Centralized Supabase service providing clean separation between:
    1. Standard public / anon client (for public queries and user authentication sessions).
    2. Administrative service-role client (for backend business logic, table operations,
       and Supabase Auth Admin APIs like create_user, delete_user, update_user_by_id).
    """

    def __init__(self):
        self.url = os.getenv('SUPABASE_URL', '').strip()
        # Public / anon key for client-level auth
        self.publishable_key = (os.getenv('SUPABASE_PUBLISHABLE_KEY') or 
                               os.getenv('SUPABASE_KEY', '')).strip()
        if self.publishable_key.startswith('ssb_'):
            self.publishable_key = self.publishable_key[1:]

        # Backend-only service-role key for administrative operations
        self.secret_key = os.getenv('SUPABASE_SECRET_KEY', '').strip()
        if self.secret_key.startswith('ssb_'):
            self.secret_key = self.secret_key[1:]

        self.client = None
        self.admin_client = None
        self._init_clients()

    def _init_clients(self):
        if not self.url or ('your-project-id' in self.url):
            logger.info("Supabase URL not configured. Operating in graceful configuration mode.")
            return

        from supabase import create_client

        # Initialize public/anon client
        if self.publishable_key and 'your-supabase' not in self.publishable_key:
            try:
                self.client = create_client(self.url, self.publishable_key)
                logger.info("Supabase public client initialized successfully.")
            except Exception as e:
                logger.warning(f"Could not initialize Supabase public client: {e}")
                self.client = None

        # Initialize backend service-role admin client
        if self.secret_key and 'your-supabase' not in self.secret_key:
            try:
                self.admin_client = create_client(self.url, self.secret_key)
                logger.info("Supabase service-role admin client initialized successfully.")
            except Exception as e:
                logger.warning(f"Could not initialize Supabase service-role client: {e}")
                self.admin_client = None

        # Fallback: if only one client was initialized, allow cross-fallback
        if not self.client and self.admin_client:
            self.client = self.admin_client
        if not self.admin_client and self.client:
            self.admin_client = self.client

    @property
    def is_configured(self) -> bool:
        return self.client is not None or self.admin_client is not None

    @property
    def is_admin_configured(self) -> bool:
        return self.admin_client is not None and hasattr(self.admin_client, 'auth') and hasattr(self.admin_client.auth, 'admin')

    @property
    def admin_auth(self):
        """Returns the auth.admin interface of the service-role client."""
        if self.admin_client and hasattr(self.admin_client, 'auth'):
            return getattr(self.admin_client.auth, 'admin', None)
        return None

    def get_table(self, table_name: str, as_admin: bool = True):
        """
        Returns a table query builder.
        Defaults to administrative service-role client for backend operations,
        preventing RLS blockage on server-side tasks.
        """
        if as_admin and self.admin_client is not None:
            return self.admin_client.table(table_name)
        if self.client is not None:
            return self.client.table(table_name)
        return None

    def create_auth_client(self):
        """
        Creates an isolated client instance for user sign-in operations,
        ensuring user tokens never mutate global singleton client state.
        """
        if not self.url or not self.publishable_key:
            return None
        try:
            from supabase import create_client
            return create_client(self.url, self.publishable_key)
        except Exception as e:
            logger.error(f"Error creating isolated Supabase client: {e}")
            return None

# Global singleton service
db_service = SupabaseService()
