"""Celery tasks of the deliverables app."""

from smtplib import SMTPException

from celery import shared_task
from django.core.cache import cache
from django.utils import timezone
from django.utils.translation import gettext as _

from apps.abstracts.emails import send_user_email
from apps.contracts.models import ContractStatus
from apps.deliverables.models import Deliverable, DeliverableStatsSnapshot

EMAIL_RETRY = {
    "autoretry_for": (SMTPException, ConnectionError),
    "retry_backoff": True,
    "max_retries": 3,
}


def _get(deliverable_id: int) -> Deliverable:
    return Deliverable.objects.select_related(
        "contract",
        "contract__collaboration",
        "contract__collaboration__blogger",
        "contract__collaboration__campaign",
        "contract__collaboration__campaign__business",
    ).get(id=deliverable_id)


@shared_task(name="deliverables.notify_business_deliverable_submitted", **EMAIL_RETRY)
def notify_business_deliverable_submitted(deliverable_id: int) -> str:
    """Email the business: the blogger submitted a post."""
    post: Deliverable = _get(deliverable_id)
    collaboration = post.contract.collaboration
    return send_user_email(
        collaboration.campaign.business,
        lambda: (
            _("CollabHub: a post was submitted"),
            _("%(blogger)s submitted a post for '%(title)s': %(url)s")
            % {
                "blogger": collaboration.blogger.full_name,
                "title": collaboration.campaign.title,
                "url": post.post_url,
            },
        ),
    )


@shared_task(name="deliverables.notify_blogger_decision", **EMAIL_RETRY)
def notify_blogger_decision(deliverable_id: int) -> str:
    """Email the blogger: the post was approved or sent back."""
    post: Deliverable = _get(deliverable_id)
    return send_user_email(
        post.contract.collaboration.blogger,
        lambda: (
            _("CollabHub: your post was checked"),
            _("Your post %(url)s is now: %(status)s. %(comment)s")
            % {
                "url": post.post_url,
                "status": post.get_status_display(),
                "comment": post.business_comment,
            },
        ),
    )


@shared_task(name="deliverables.snapshot_deliverable_stats")
def snapshot_deliverable_stats() -> str:
    """Every night: one stats row per post of running contracts (bulk_create)."""
    today = timezone.now().date()
    posts = Deliverable.objects.alive().filter(
        contract__status=ContractStatus.IN_PROGRESS,
        contract__deleted_at__isnull=True,
    )
    done = set(
        DeliverableStatsSnapshot.objects.alive()
        .filter(date=today)
        .values_list("deliverable_id", flat=True)
    )
    rows = [
        DeliverableStatsSnapshot(
            deliverable=post,
            date=today,
            views=post.views,
            likes=post.likes,
            comments=post.comments,
        )
        for post in posts
        if post.id not in done
    ]
    DeliverableStatsSnapshot.objects.bulk_create(rows)
    cache.delete_pattern("deliverables:analytics:*")
    return f"Saved {len(rows)} snapshots"
