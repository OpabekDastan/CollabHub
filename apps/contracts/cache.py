"""Redis keys of the contracts app."""

from django.core.cache import cache

SUMMARY_KEY = "contracts:summary:{contract_id}"
SUMMARY_TIMEOUT = 60 * 10  # 10 minutes


def summary_key(contract_id: int) -> str:
    """Key of the cached summary of one contract."""
    return SUMMARY_KEY.format(contract_id=contract_id)


def clear_summary(contract_id: int) -> None:
    """Drop the summary after items, status or posts changed."""
    cache.delete(summary_key(contract_id))
