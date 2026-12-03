"""Redis keys of the deliverables app."""

from django.core.cache import cache

CONTRACT_ANALYTICS_KEY = "deliverables:analytics:contract:{contract_id}"
BLOGGER_ANALYTICS_KEY = "deliverables:analytics:blogger:{blogger_id}"
ANALYTICS_TIMEOUT = 60 * 10  # 10 minutes


def contract_key(contract_id: int) -> str:
    """Key of the analytics of one contract."""
    return CONTRACT_ANALYTICS_KEY.format(contract_id=contract_id)


def blogger_key(blogger_id: int) -> str:
    """Key of the analytics of one blogger (user id)."""
    return BLOGGER_ANALYTICS_KEY.format(blogger_id=blogger_id)


def clear_analytics(contract_id: int, blogger_id: int) -> None:
    """Drop contract and blogger analytics after a post or a review changed."""
    cache.delete_many([contract_key(contract_id), blogger_key(blogger_id)])
