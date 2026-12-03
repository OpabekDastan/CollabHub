"""Permissions of the deliverables app."""

from typing import Any

from django.utils.translation import gettext_lazy as _
from rest_framework.permissions import BasePermission
from rest_framework.request import Request as DRFRequest

from apps.contracts.permissions import IsContractParticipant  # noqa: F401
from apps.deliverables.models import Deliverable, Review


class IsDeliverableBlogger(BasePermission):
    """Only the blogger who submitted the post."""

    message = _("Only the blogger of this post can do this.")

    def has_permission(self, request: DRFRequest, view: Any) -> bool:
        """Logged in users only."""
        return bool(request.user and request.user.is_authenticated)

    def has_object_permission(
        self, request: DRFRequest, view: Any, obj: Deliverable
    ) -> bool:
        """The contract of the post belongs to this blogger."""
        return obj.contract.collaboration.blogger_id == request.user.id


class IsContractBusinessOfDeliverable(BasePermission):
    """Only the business of the contract checks the post."""

    message = _("Only the business of this contract can check posts.")

    def has_permission(self, request: DRFRequest, view: Any) -> bool:
        """Logged in users only."""
        return bool(request.user and request.user.is_authenticated)

    def has_object_permission(
        self, request: DRFRequest, view: Any, obj: Deliverable
    ) -> bool:
        """The campaign of the contract belongs to this business."""
        return obj.contract.collaboration.campaign.business_id == request.user.id


class IsReviewAuthor(BasePermission):
    """Only the author changes or deletes a review."""

    message = _("Only the author of the review can do this.")

    def has_permission(self, request: DRFRequest, view: Any) -> bool:
        """Logged in users only."""
        return bool(request.user and request.user.is_authenticated)

    def has_object_permission(
        self, request: DRFRequest, view: Any, obj: Review
    ) -> bool:
        """The review was written by this user."""
        return obj.author_id == request.user.id


class CanViewContractAnalytics(BasePermission):
    """Analytics of a contract: only its two sides (or an admin)."""

    message = _("You are not a participant of this contract.")

    def has_permission(self, request: DRFRequest, view: Any) -> bool:
        """Logged in users only."""
        return bool(request.user and request.user.is_authenticated)

    def has_object_permission(self, request: DRFRequest, view: Any, obj: Any) -> bool:
        """obj is a Contract."""
        return request.user.is_staff or request.user.id in (
            obj.collaboration.blogger_id,
            obj.collaboration.campaign.business_id,
        )
