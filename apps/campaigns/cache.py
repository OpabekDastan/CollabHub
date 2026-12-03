"""Redis keys of the campaigns app: one place for views, tasks and other apps."""

import hashlib
from typing import Any

from django.core.cache import cache

ACTIVE_LIST_KEY = "campaigns:active:{query_hash}"
ACTIVE_LIST_PATTERN = "campaigns:active:*"
ACTIVE_LIST_TIMEOUT = 60 * 5  # 5 minutes
STATS_KEY = "campaigns:stats:{campaign_id}"
ANALYTICS_KEY = "campaigns:analytics:{campaign_id}"
STATS_TIMEOUT = 60 * 10  # 10 minutes


def active_list_key(query_params: Any) -> str:
    """Key of one page of the public list: the same filters -> the same key."""
    pairs: list[str] = sorted(
        f"{name}={value}"
        for name in query_params
        for value in query_params.getlist(name)
    )
    query_hash: str = hashlib.md5("&".join(pairs).encode()).hexdigest()
    return ACTIVE_LIST_KEY.format(query_hash=query_hash)


def clear_active_lists() -> None:
    """Drop every cached page of the public list after any campaign change."""
    cache.delete_pattern(ACTIVE_LIST_PATTERN)


def stats_key(campaign_id: int) -> str:
    """Key of the application counters of one campaign."""
    return STATS_KEY.format(campaign_id=campaign_id)


def analytics_key(campaign_id: int) -> str:
    """Key of the post analytics of one campaign."""
    return ANALYTICS_KEY.format(campaign_id=campaign_id)


def clear_campaign_numbers(campaign_id: int) -> None:
    """Drop stats and analytics of one campaign and the public lists."""
    cache.delete_many([stats_key(campaign_id), analytics_key(campaign_id)])
    clear_active_lists()
