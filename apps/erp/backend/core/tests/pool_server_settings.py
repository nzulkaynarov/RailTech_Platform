"""Settings of the throwaway daphne that test_aborted_requests_pool starts: the real ERP plus a few probe routes."""

from core.settings import *  # noqa: F401,F403

ROOT_URLCONF = "core.tests.pool_server_urls"
