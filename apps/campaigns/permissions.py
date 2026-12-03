"""Permissions of the campaigns app."""

from typing import Any

from django.utils.translation import gettext_lazy as _
from rest_framework.permissions import BasePermission
from rest_framework.request import Request as DRFRequest

from apps.campaigns.models import Campaign, CampaignStatus


class IsCampaignOwner(BasePermission):
    """Only the business that created the campaign (or an admin)."""

    message = _("Only the owner of the campaign can do this.")

    def has_permission(self, request: DRFRequest, view: Any) -> bool:
        """The user must be logged in, the object check decides."""
        return bool(request.user and request.user.is_authenticated)

    def has_object_permission(
        self, request: DRFRequest, view: Any, obj: Campaign
    ) -> bool:
        """The campaign belongs to this user."""
        return request.user.is_staff or obj.business_id == request.user.id


class CampaignIsEditable(BasePermission):
    """A closed campaign cannot be changed any more."""

    message = _("A closed campaign cannot be changed.")

    def has_permission(self, request: DRFRequest, view: Any) -> bool:
        """Nothing to check before the object is found."""
        return True

    def has_object_permission(
        self, request: DRFRequest, view: Any, obj: Campaign
    ) -> bool:
        """The status is not closed."""
        return obj.status != CampaignStatus.CLOSED


class CanViewCampaign(BasePermission):
    """An active campaign is public. Drafts and closed ones: only the owner."""

    message = _("This campaign is not public.")

    def has_permission(self, request: DRFRequest, view: Any) -> bool:
        """Guests may read active campaigns too."""
        return True

    def has_object_permission(
        self, request: DRFRequest, view: Any, obj: Campaign
    ) -> bool:
        """Active for everybody, otherwise the owner or an admin."""
        if obj.status == CampaignStatus.ACTIVE:
            return True
        user: Any = request.user
        if not (user and user.is_authenticated):
            return False
        if user.is_staff or obj.business_id == user.id:
            return True
        # a blogger who applied keeps access to the campaign after it closes
        return obj.collaborations.filter(
            blogger_id=user.id, deleted_at__isnull=True
        ).exists()
