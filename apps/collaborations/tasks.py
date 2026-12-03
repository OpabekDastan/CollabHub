"""Celery tasks of the collaborations app."""

from datetime import timedelta
from smtplib import SMTPException

from celery import shared_task
from django.db import transaction
from django.db.models import Q, QuerySet
from django.utils import timezone
from django.utils.translation import gettext as _

from apps.abstracts.emails import send_user_email
from apps.campaigns.models import CampaignStatus
from apps.collaborations.cache import clear_history, clear_incoming
from apps.collaborations.models import Collaboration, CollaborationStatus
from apps.contracts.models import ContentType, Contract, ContractItem, ContractStatus

STALE_DAYS = 7
EMAIL_RETRY = {
    "autoretry_for": (SMTPException, ConnectionError),
    "retry_backoff": True,
    "max_retries": 3,
}


def _get(collaboration_id: int) -> Collaboration:
    return Collaboration.objects.select_related(
        "campaign", "campaign__business", "blogger"
    ).get(id=collaboration_id)


@shared_task(name="collaborations.notify_business_new_application", **EMAIL_RETRY)
def notify_business_new_application(collaboration_id: int) -> str:
    """Email the business: a blogger applied to its campaign."""
    collaboration: Collaboration = _get(collaboration_id)
    business = collaboration.campaign.business
    return send_user_email(
        business,
        lambda: (
            _("CollabHub: a new application"),
            _("%(blogger)s applied to '%(title)s' with the price %(price)s KZT.")
            % {
                "blogger": collaboration.blogger.full_name,
                "title": collaboration.campaign.title,
                "price": collaboration.offered_price,
            },
        ),
    )


@shared_task(name="collaborations.notify_blogger_decision", **EMAIL_RETRY)
def notify_blogger_decision(collaboration_id: int) -> str:
    """Email the blogger: the application was accepted or rejected."""
    collaboration: Collaboration = _get(collaboration_id)
    return send_user_email(
        collaboration.blogger,
        lambda: (
            _("CollabHub: an answer to your application"),
            _("Your application to '%(title)s' is now: %(status)s.")
            % {
                "title": collaboration.campaign.title,
                "status": collaboration.get_status_display(),
            },
        ),
    )


@shared_task(name="collaborations.create_contract_draft")
def create_contract_draft(collaboration_id: int) -> str:
    """After accept: a draft contract with the price and the campaign end date."""
    collaboration: Collaboration = _get(collaboration_id)
    if collaboration.status != CollaborationStatus.ACCEPTED:
        return f"Collaboration {collaboration_id} is not accepted"
    with transaction.atomic():
        exists: bool = (
            Contract.objects.alive()
            .filter(collaboration=collaboration)
            .exclude(status=ContractStatus.CANCELLED)
            .exists()
        )
        if exists:
            return f"Contract for {collaboration_id} already exists"
        contract: Contract = Contract.objects.create(
            collaboration=collaboration,
            total_amount=collaboration.offered_price,
            deadline=collaboration.campaign.end_date,
            status=ContractStatus.DRAFT,
        )
        ContractItem.objects.create(
            contract=contract,
            content_type=ContentType.POST,
            quantity=1,
            price=collaboration.offered_price,
        )
    return f"Draft contract {contract.pk} created"


@shared_task(name="collaborations.expire_stale_collaborations")
def expire_stale_collaborations() -> str:
    """Every night: 'sent' older than 7 days or to closed campaigns -> expired."""
    deadline = timezone.now() - timedelta(days=STALE_DAYS)
    stale: QuerySet[Collaboration] = (
        Collaboration.objects.alive()
        .select_related("campaign")
        .filter(status=CollaborationStatus.SENT)
        .filter(Q(created_at__lt=deadline) | Q(campaign__status=CampaignStatus.CLOSED))
    )
    count: int = 0
    for collaboration in stale:
        collaboration.status = CollaborationStatus.EXPIRED
        collaboration.status_comment = _("No answer in time.")
        collaboration.save()  # save() writes the history row
        clear_history(collaboration.pk)
        clear_incoming(collaboration.campaign.business_id)
        count += 1
    return f"Expired {count} applications"
