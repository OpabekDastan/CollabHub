"""Celery tasks of the campaigns app."""

from smtplib import SMTPException

from celery import shared_task
from django.db.models import QuerySet
from django.utils import timezone
from django.utils.translation import gettext as _

from apps.abstracts.emails import send_user_email
from apps.campaigns.cache import clear_active_lists
from apps.campaigns.models import Campaign, CampaignStatus
from apps.users.models import CustomUser, UserRole


@shared_task(
    name="campaigns.notify_niche_bloggers",
    autoretry_for=(SMTPException, ConnectionError),
    retry_backoff=True,
    max_retries=3,
)
def notify_niche_bloggers(campaign_id: int) -> str:
    """After activation: email every blogger of the niche, in their language."""
    campaign: Campaign = Campaign.objects.select_related("niche").get(id=campaign_id)
    bloggers: QuerySet[CustomUser] = (
        CustomUser.objects.alive()
        .filter(
            role=UserRole.BLOGGER,
            is_active=True,
            blogger_profile__niches=campaign.niche,
            blogger_profile__deleted_at__isnull=True,
        )
        .distinct()
    )

    sent: int = 0
    for blogger in bloggers:
        send_user_email(
            blogger,
            lambda b=blogger: (
                _("CollabHub: a new campaign in your niche"),
                _(
                    "Hello, %(name)s! A new campaign '%(title)s' with a budget of "
                    "%(budget)s KZT is open. Apply on CollabHub."
                )
                % {
                    "name": b.full_name,
                    "title": campaign.title,
                    "budget": campaign.budget,
                },
            ),
        )
        sent += 1
    return f"Notified {sent} bloggers about campaign {campaign_id}"


@shared_task(name="campaigns.close_expired_campaigns")
def close_expired_campaigns() -> str:
    """Every night: close active campaigns whose end date has passed."""
    today = timezone.now().date()
    closed: int = (
        Campaign.objects.alive()
        .filter(status=CampaignStatus.ACTIVE, end_date__lt=today)
        .update(status=CampaignStatus.CLOSED, updated_at=timezone.now())
    )
    if closed:
        clear_active_lists()
    return f"Closed {closed} expired campaigns"
