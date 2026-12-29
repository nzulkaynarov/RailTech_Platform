"""views package — split from a monolithic module.

Public API re-exported so existing import paths keep working.
"""

from .exchange_rates import CurrentRateView, ExchangeRateJournalView, ManualRateView, RateNoticeView
from .settings import SystemSettingSerializer, SystemSettingsView
from .stats import PageStatsView, PlatformDashboardView

__all__ = [
    "CurrentRateView",
    "ExchangeRateJournalView",
    "ManualRateView",
    "RateNoticeView",
    "PageStatsView",
    "PlatformDashboardView",
    "SystemSettingSerializer",
    "SystemSettingsView",
]
