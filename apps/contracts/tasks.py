"""Celery tasks of the contracts app."""

from datetime import timedelta
from decimal import Decimal
from smtplib import SMTPException

from celery import shared_task
from django.db.models import F, Sum
from django.utils import timezone
from django.utils.translation import gettext as _

from apps.abstracts.emails import send_user_email
from apps.contracts.cache import clear_summary
from apps.contracts.models import Contract, ContractItem, ContractStatus

REMIND_DAYS_BEFORE = 2
EMAIL_RETRY = {
    "autoretry_for": (SMTPException, ConnectionError),
    "retry_backoff": True,
    "max_retries": 3,
}


def _get(contract_id: int) -> Contract:
    return Contract.objects.select_related(
        "collaboration",
        "collaboration__blogger",
        "collaboration__campaign",
        "collaboration__campaign__business",
    ).get(id=contract_id)


@shared_task(name="contracts.notify_contract_status_changed", **EMAIL_RETRY)
def notify_contract_status_changed(contract_id: int, actor_id: int) -> str:
    """Email the other side of the contract about the new status."""
    contract: Contract = _get(contract_id)
    blogger = contract.collaboration.blogger
    business = contract.collaboration.campaign.business
    receiver = business if actor_id == blogger.id else blogger
    return send_user_email(
        receiver,
        lambda: (
            _("CollabHub: contract #%(id)s changed") % {"id": contract.pk},
            _("The contract for '%(title)s' is now: %(status)s.")
            % {
                "title": contract.collaboration.campaign.title,
                "status": contract.get_status_display(),
            },
        ),
    )


@shared_task(name="contracts.recalculate_contract_total")
def recalculate_contract_total(contract_id: int) -> str:
    """total_amount = sum of quantity * price of the live items."""
    total: Decimal = (
        ContractItem.objects.alive()
        .filter(contract_id=contract_id)
        .aggregate(total=Sum(F("quantity") * F("price"), default=Decimal("0")))["total"]
    )
    Contract.objects.filter(id=contract_id).update(
        total_amount=total, updated_at=timezone.now()
    )
    clear_summary(contract_id)
    return f"Contract {contract_id} total = {total}"


@shared_task(name="contracts.remind_contract_deadlines")
def remind_contract_deadlines() -> str:
    """Every morning: bloggers 2 days before the deadline, businesses if overdue."""
    today = timezone.now().date()
    running = Contract.objects.alive().filter(status=ContractStatus.IN_PROGRESS)
    soon = running.filter(deadline=today + timedelta(days=REMIND_DAYS_BEFORE))
    overdue = running.filter(deadline__lt=today)
    sent: int = 0
    for contract_id in soon.values_list("id", flat=True):
        contract: Contract = _get(contract_id)
        send_user_email(
            contract.collaboration.blogger,
            lambda c=contract: (
                _("CollabHub: the deadline is close"),
                _("Contract #%(id)s must be done by %(date)s.")
                % {"id": c.pk, "date": c.deadline},
            ),
        )
        sent += 1
    for contract_id in overdue.values_list("id", flat=True):
        contract = _get(contract_id)
        send_user_email(
            contract.collaboration.campaign.business,
            lambda c=contract: (
                _("CollabHub: a contract is overdue"),
                _("Contract #%(id)s passed its deadline %(date)s.")
                % {"id": c.pk, "date": c.deadline},
            ),
        )
        sent += 1
    return f"Sent {sent} reminders"
