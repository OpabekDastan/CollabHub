"""Permissions of the contracts app (deliverables use them too)."""

from typing import Any

from django.utils.translation import gettext_lazy as _
from rest_framework.permissions import BasePermission
from rest_framework.request import Request as DRFRequest

from apps.contracts.models import Contract, ContractStatus


def contract_of(obj: Any) -> Contract:
    """The contract of a contract, an item or a post."""
    return obj if isinstance(obj, Contract) else obj.contract


def business_id_of(contract: Contract) -> int:
    """Id of the business that owns the campaign of the contract."""
    return contract.collaboration.campaign.business_id


def blogger_id_of(contract: Contract) -> int:
    """Id of the blogger of the contract."""
    return contract.collaboration.blogger_id


class IsContractParticipant(BasePermission):
    """The blogger or the business of the contract (or an admin)."""

    message = _("You are not a participant of this contract.")

    def has_permission(self, request: DRFRequest, view: Any) -> bool:
        """Logged in users only, the object check decides."""
        return bool(request.user and request.user.is_authenticated)

    def has_object_permission(self, request: DRFRequest, view: Any, obj: Any) -> bool:
        """One of the two sides."""
        contract: Contract = contract_of(obj)
        return request.user.is_staff or request.user.id in (
            business_id_of(contract),
            blogger_id_of(contract),
        )


class IsContractBusiness(BasePermission):
    """Only the business side of the contract."""

    message = _("Only the business of this contract can do this.")

    def has_permission(self, request: DRFRequest, view: Any) -> bool:
        """Logged in users only."""
        return bool(request.user and request.user.is_authenticated)

    def has_object_permission(self, request: DRFRequest, view: Any, obj: Any) -> bool:
        """The campaign of the contract belongs to the user."""
        return business_id_of(contract_of(obj)) == request.user.id


class IsContractBlogger(BasePermission):
    """Only the blogger side of the contract."""

    message = _("Only the blogger of this contract can do this.")

    def has_permission(self, request: DRFRequest, view: Any) -> bool:
        """Logged in users only."""
        return bool(request.user and request.user.is_authenticated)

    def has_object_permission(self, request: DRFRequest, view: Any, obj: Any) -> bool:
        """The user is the blogger of the contract."""
        return blogger_id_of(contract_of(obj)) == request.user.id


class ContractIsDraft(BasePermission):
    """A contract (and its items) can be changed only while it is a draft."""

    message = _("Only a draft contract can be changed.")

    def has_permission(self, request: DRFRequest, view: Any) -> bool:
        """Nothing to check before the object is found."""
        return True

    def has_object_permission(self, request: DRFRequest, view: Any, obj: Any) -> bool:
        """The status is draft."""
        return contract_of(obj).status == ContractStatus.DRAFT
