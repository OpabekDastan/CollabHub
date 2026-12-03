"""Redis keys of the collaborations app: one place for views and tasks."""

from django.core.cache import cache

INCOMING_COUNT_KEY = "collaborations:incoming_count:{business_id}"
INCOMING_COUNT_TIMEOUT = 60 * 5  # 5 minutes
HISTORY_KEY = "collaborations:history:{collaboration_id}"
HISTORY_TIMEOUT = 60 * 10  # 10 minutes


def incoming_count_key(business_id: int) -> str:
    """Key of the counter of applications that wait for the business."""
    return INCOMING_COUNT_KEY.format(business_id=business_id)


def history_key(collaboration_id: int) -> str:
    """Key of the cached status history of one collaboration."""
    return HISTORY_KEY.format(collaboration_id=collaboration_id)


def get_incoming_count(business_id: int) -> int:
    """How many applications with status 'sent' wait for this business."""
    from apps.collaborations.models import Collaboration, CollaborationStatus

    key: str = incoming_count_key(business_id)
    count: int | None = cache.get(key)
    if count is None:
        count = (
            Collaboration.objects.alive()
            .filter(
                campaign__business_id=business_id,
                status=CollaborationStatus.SENT,
            )
            .count()
        )
        cache.set(key, count, INCOMING_COUNT_TIMEOUT)
    return count


def clear_incoming(business_id: int) -> None:
    """Drop the counter: a new application came or one was decided."""
    cache.delete(incoming_count_key(business_id))


def clear_history(collaboration_id: int) -> None:
    """Drop the cached history after the status changed."""
    cache.delete(history_key(collaboration_id))
