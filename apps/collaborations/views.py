"""API of the collaborations app: applications of bloggers to campaigns."""

from typing import Any

from django.db.models import Q, QuerySet
from django.utils.translation import gettext as _
from rest_framework.pagination import PageNumberPagination
from rest_framework.permissions import BasePermission, IsAdminUser
from rest_framework.request import Request as DRFRequest
from rest_framework.response import Response as DRFResponse
from rest_framework.status import (
    HTTP_201_CREATED,
    HTTP_204_NO_CONTENT,
    HTTP_403_FORBIDDEN,
)
from rest_framework.viewsets import ViewSet

from apps.abstracts.decorators import (
    find_queryset_object_by_query_pk,
    validate_serializer_data,
)
from apps.abstracts.mixins import DRFResponseMixin
from apps.abstracts.ratelimit import rate_limit
from apps.collaborations.cache import add_incoming, clear_history
from apps.collaborations.models import Collaboration, CollaborationStatus
from apps.collaborations.permissions import (
    CollaborationIsPending,
    IsCollaborationBlogger,
    IsCollaborationParticipant,
)
from apps.collaborations.serializers import (
    CollaborationCreateSerializer,
    CollaborationDetailSerializer,
    CollaborationFilterSerializer,
    CollaborationListSerializer,
    CollaborationUpdateSerializer,
)
from apps.users.permissions import IsBlogger

COLLABORATIONS: QuerySet = Collaboration.objects.alive().select_related(
    "campaign",
    "blogger",
)


def apply_filters(queryset: QuerySet, filters: dict[str, Any]) -> QuerySet:
    """Filter a list by ?status= and ?campaign= if they are given."""
    if filters.get("status"):
        queryset = queryset.filter(status=filters["status"])
    if filters.get("campaign"):
        queryset = queryset.filter(campaign_id=filters["campaign"])
    return queryset


class CollaborationViewSet(DRFResponseMixin, ViewSet):
    """Applications of bloggers to campaigns."""

    pagination_class = PageNumberPagination

    def get_permissions(self) -> list[BasePermission]:
        """Permissions of the standard methods. Actions set their own."""
        by_action: dict[str, tuple] = {
            "create": (IsBlogger,),
            "retrieve": (IsCollaborationParticipant,),
            "update": (IsCollaborationBlogger, CollaborationIsPending),
            "partial_update": (IsCollaborationBlogger, CollaborationIsPending),
            "destroy": (IsCollaborationBlogger | IsAdminUser,),
        }
        classes: Any = by_action.get(self.action, self.permission_classes)
        return [permission() for permission in classes]

    def visible_for(self, user: Any) -> QuerySet:
        """Admin sees all, a blogger sees own, a business sees its campaigns."""
        if user.is_staff:
            return COLLABORATIONS.all()
        return COLLABORATIONS.filter(Q(blogger=user) | Q(campaign__business=user))

    # ---------------- CRUD ----------------

    @validate_serializer_data(CollaborationFilterSerializer)
    def list(self, request: DRFRequest, *args: Any, **kwargs: Any) -> DRFResponse:
        """GET collaborations: the list the user is allowed to see."""
        queryset: QuerySet = apply_filters(
            self.visible_for(request.user),
            kwargs["validated_data"],
        )
        return self.get_drf_response(
            request=request,
            data=queryset,
            serializer_class=CollaborationListSerializer,
            many=True,
            paginator=self.pagination_class(),
        )

    @find_queryset_object_by_query_pk(COLLABORATIONS, "Collaboration")
    def retrieve(self, request: DRFRequest, *args: Any, **kwargs: Any) -> DRFResponse:
        """GET collaborations/<pk>: one collaboration for its participants."""
        collaboration: Collaboration = kwargs["object"]
        self.check_object_permissions(request, collaboration)
        return self.get_drf_response(
            request=request,
            data=collaboration,
            serializer_class=CollaborationDetailSerializer,
        )

    @rate_limit(scope="user", limit=10, period="minute")
    @validate_serializer_data(CollaborationCreateSerializer)
    def create(self, request: DRFRequest, *args: Any, **kwargs: Any) -> DRFResponse:
        """POST collaborations: a blogger applies to an active campaign."""
        collaboration: Collaboration = kwargs["serializer"].save(
            blogger=request.user,
        )
        add_incoming(collaboration.campaign.business_id)
        return self.get_drf_response(
            request=request,
            data=collaboration,
            serializer_class=CollaborationDetailSerializer,
            status_code=HTTP_201_CREATED,
        )

    @find_queryset_object_by_query_pk(COLLABORATIONS, "Collaboration")
    @validate_serializer_data(CollaborationUpdateSerializer)
    def update(self, request: DRFRequest, *args: Any, **kwargs: Any) -> DRFResponse:
        """PUT collaborations/<pk>: the blogger changes message and price."""
        collaboration: Collaboration = kwargs["object"]
        self.check_object_permissions(request, collaboration)
        collaboration = kwargs["serializer"].save()
        return self.get_drf_response(
            request=request,
            data=collaboration,
            serializer_class=CollaborationDetailSerializer,
        )

    def partial_update(
        self,
        request: DRFRequest,
        *args: Any,
        **kwargs: Any,
    ) -> DRFResponse:
        """PATCH collaborations/<pk>: the same as PUT, fields are optional."""
        return self.update(request, *args, **kwargs)

    @find_queryset_object_by_query_pk(COLLABORATIONS, "Collaboration")
    def destroy(self, request: DRFRequest, *args: Any, **kwargs: Any) -> DRFResponse:
        """DELETE collaborations/<pk>: soft delete by the blogger or an admin."""
        collaboration: Collaboration = kwargs["object"]
        self.check_object_permissions(request, collaboration)
        is_pending: bool = collaboration.status == CollaborationStatus.SENT
        if not request.user.is_staff and not is_pending:
            return DRFResponse(
                data={
                    "detail": _(
                        "You can delete only an application with status 'sent'."
                    )
                },
                status=HTTP_403_FORBIDDEN,
            )
        collaboration.delete()
        clear_history(collaboration.id)
        return DRFResponse(status=HTTP_204_NO_CONTENT)
