"""API of the collaborations app: applications of bloggers to campaigns."""

from typing import Any

from django.core.cache import cache
from django.db import transaction
from django.db.models import Q, QuerySet
from django.utils.translation import gettext as _
from rest_framework.decorators import action
from rest_framework.permissions import BasePermission, IsAdminUser, IsAuthenticated
from rest_framework.request import Request as DRFRequest
from rest_framework.response import Response as DRFResponse
from rest_framework.status import (
    HTTP_200_OK,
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
from apps.abstracts.pagination import FlexiblePagination
from apps.abstracts.ratelimit import rate_limit
from apps.campaigns.cache import clear_campaign_numbers
from apps.collaborations.cache import (
    HISTORY_TIMEOUT,
    clear_history,
    clear_incoming,
    get_incoming_count,
    history_key,
)
from apps.collaborations.models import (
    Collaboration,
    CollaborationStatus,
    CollaborationStatusHistory,
)
from apps.collaborations.permissions import (
    CollaborationIsPending,
    IsAdminOrParticipantReadOnly,
    IsCampaignOwnerOfCollaboration,
    IsCollaborationBlogger,
    IsCollaborationParticipant,
)
from apps.collaborations.serializers import (
    CollaborationCreateSerializer,
    CollaborationDecisionSerializer,
    CollaborationDetailSerializer,
    CollaborationFilterSerializer,
    CollaborationListSerializer,
    CollaborationRejectSerializer,
    CollaborationUpdateSerializer,
    StatusHistorySerializer,
)
from apps.collaborations.tasks import (
    create_contract_draft,
    notify_blogger_decision,
    notify_business_new_application,
)
from apps.users.permissions import IsBlogger, IsBusiness

COLLABORATIONS: QuerySet = Collaboration.objects.alive().select_related(
    "campaign",
    "campaign__niche",
    "campaign__business",
    "campaign__business__business_profile",
    "blogger",
    "blogger__blogger_profile",
)


def apply_filters(queryset: QuerySet, filters: dict[str, Any]) -> QuerySet:
    """Filter a list by ?status=, ?campaign=, ?search= and sort by ?ordering=."""
    if filters.get("status"):
        queryset = queryset.filter(status=filters["status"])
    if filters.get("campaign"):
        queryset = queryset.filter(campaign_id=filters["campaign"])
    search: str = (filters.get("search") or "").strip()
    if search:
        queryset = queryset.filter(
            Q(campaign__title__icontains=search)
            | Q(blogger__full_name__icontains=search)
            | Q(message__icontains=search)
        )
    return queryset.order_by(filters.get("ordering") or "-created_at", "-id")


class CollaborationViewSet(DRFResponseMixin, ViewSet):
    """Applications of bloggers to campaigns."""

    pagination_class = FlexiblePagination

    def get_permissions(self) -> list[BasePermission]:
        """Permissions of the standard methods. Actions set their own."""
        by_action: dict[str, tuple] = {
            "create": (IsBlogger,),
            "retrieve": (IsCollaborationParticipant,),
            "update": (IsCollaborationBlogger, CollaborationIsPending),
            "partial_update": (IsCollaborationBlogger, CollaborationIsPending),
            "destroy": (IsCollaborationBlogger | IsAdminUser,),
            "accept": (IsCampaignOwnerOfCollaboration, CollaborationIsPending),
            "reject": (IsCampaignOwnerOfCollaboration, CollaborationIsPending),
            "withdraw": (IsCollaborationBlogger, CollaborationIsPending),
            "my": (IsBlogger,),
            "incoming": (IsBusiness,),
            "incoming_count": (IsBusiness,),
            "history": (IsCollaborationParticipant,),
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
        clear_incoming(collaboration.campaign.business_id)
        clear_campaign_numbers(collaboration.campaign_id)
        transaction.on_commit(
            lambda: notify_business_new_application.delay(collaboration.pk)
        )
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
        clear_campaign_numbers(collaboration.campaign_id)
        return DRFResponse(status=HTTP_204_NO_CONTENT)

    # ---------------- Own endpoints ----------------

    def change_status(
        self,
        request: DRFRequest,
        collaboration: Collaboration,
        new_status: str,
        comment: str,
    ) -> DRFResponse:
        """Save the new status through save(), so a history row is written."""
        collaboration.status = new_status
        collaboration.status_comment = comment
        collaboration.save()
        clear_history(collaboration.pk)
        clear_campaign_numbers(collaboration.campaign_id)
        clear_incoming(collaboration.campaign.business_id)
        return self.get_drf_response(
            request=request,
            data=COLLABORATIONS.get(pk=collaboration.pk),
            serializer_class=CollaborationDetailSerializer,
        )

    @action(methods=("POST",), detail=True, url_path="accept", url_name="accept")
    @rate_limit(scope="user", limit=20, period="minute")
    @find_queryset_object_by_query_pk(COLLABORATIONS, "Collaboration")
    @validate_serializer_data(CollaborationDecisionSerializer)
    def accept(self, request: DRFRequest, *args: Any, **kwargs: Any) -> DRFResponse:
        """POST collaborations/<pk>/accept: the business says yes.

        A draft contract is created for the pair right after the commit.
        """
        collaboration: Collaboration = kwargs["object"]
        self.check_object_permissions(request, collaboration)
        with transaction.atomic():
            response: DRFResponse = self.change_status(
                request,
                collaboration,
                CollaborationStatus.ACCEPTED,
                kwargs["validated_data"].get("comment", ""),
            )
            pk: int = collaboration.pk
            transaction.on_commit(lambda: create_contract_draft.delay(pk))
            transaction.on_commit(lambda: notify_blogger_decision.delay(pk))
        return response

    @action(methods=("POST",), detail=True, url_path="reject", url_name="reject")
    @rate_limit(scope="user", limit=20, period="minute")
    @find_queryset_object_by_query_pk(COLLABORATIONS, "Collaboration")
    @validate_serializer_data(CollaborationRejectSerializer)
    def reject(self, request: DRFRequest, *args: Any, **kwargs: Any) -> DRFResponse:
        """POST collaborations/<pk>/reject: the business says no with a reason."""
        collaboration: Collaboration = kwargs["object"]
        self.check_object_permissions(request, collaboration)
        with transaction.atomic():
            response: DRFResponse = self.change_status(
                request,
                collaboration,
                CollaborationStatus.REJECTED,
                kwargs["validated_data"]["comment"],
            )
            pk: int = collaboration.pk
            transaction.on_commit(lambda: notify_blogger_decision.delay(pk))
        return response

    @action(methods=("POST",), detail=True, url_path="withdraw", url_name="withdraw")
    @find_queryset_object_by_query_pk(COLLABORATIONS, "Collaboration")
    @validate_serializer_data(CollaborationDecisionSerializer)
    def withdraw(self, request: DRFRequest, *args: Any, **kwargs: Any) -> DRFResponse:
        """POST collaborations/<pk>/withdraw: the blogger takes the application back."""
        collaboration: Collaboration = kwargs["object"]
        self.check_object_permissions(request, collaboration)
        return self.change_status(
            request,
            collaboration,
            CollaborationStatus.WITHDRAWN,
            kwargs["validated_data"].get("comment", ""),
        )

    @action(methods=("GET",), detail=False, url_path="my", url_name="my")
    @validate_serializer_data(CollaborationFilterSerializer)
    def my(self, request: DRFRequest, *args: Any, **kwargs: Any) -> DRFResponse:
        """GET collaborations/my: applications of the logged-in blogger."""
        queryset: QuerySet = apply_filters(
            COLLABORATIONS.filter(blogger=request.user), kwargs["validated_data"]
        )
        return self.get_drf_response(
            request=request,
            data=queryset,
            serializer_class=CollaborationListSerializer,
            many=True,
            paginator=self.pagination_class(),
        )

    @action(methods=("GET",), detail=False, url_path="incoming", url_name="incoming")
    @validate_serializer_data(CollaborationFilterSerializer)
    def incoming(self, request: DRFRequest, *args: Any, **kwargs: Any) -> DRFResponse:
        """GET collaborations/incoming: applications to the business campaigns."""
        queryset: QuerySet = apply_filters(
            COLLABORATIONS.filter(campaign__business=request.user),
            kwargs["validated_data"],
        )
        return self.get_drf_response(
            request=request,
            data=queryset,
            serializer_class=CollaborationListSerializer,
            many=True,
            paginator=self.pagination_class(),
        )

    @action(
        methods=("GET",),
        detail=False,
        url_path="incoming-count",
        url_name="incoming-count",
    )
    def incoming_count(
        self, request: DRFRequest, *args: Any, **kwargs: Any
    ) -> DRFResponse:
        """GET collaborations/incoming-count: applications that wait for an answer."""
        return DRFResponse(
            data={"count": get_incoming_count(request.user.id)}, status=HTTP_200_OK
        )

    @action(methods=("GET",), detail=True, url_path="history", url_name="history")
    @find_queryset_object_by_query_pk(COLLABORATIONS, "Collaboration")
    def history(self, request: DRFRequest, *args: Any, **kwargs: Any) -> DRFResponse:
        """GET collaborations/<pk>/history: every status change, cached 10 min."""
        collaboration: Collaboration = kwargs["object"]
        self.check_object_permissions(request, collaboration)
        key: str = history_key(collaboration.pk)
        data: Any = cache.get(key)
        if data is None:
            rows: QuerySet = CollaborationStatusHistory.objects.alive().filter(
                collaboration=collaboration
            )
            data = StatusHistorySerializer(rows, many=True).data
            cache.set(key, data, HISTORY_TIMEOUT)
        return DRFResponse(data=data, status=HTTP_200_OK)


HISTORY: QuerySet = CollaborationStatusHistory.objects.alive().select_related(
    "collaboration", "collaboration__campaign"
)


class StatusHistoryViewSet(DRFResponseMixin, ViewSet):
    """Status history: participants read, only an admin writes by hand."""

    permission_classes = (IsAuthenticated, IsAdminOrParticipantReadOnly)

    def list(self, request: DRFRequest, *args: Any, **kwargs: Any) -> DRFResponse:
        """GET status-history?collaboration=<id>: rows the user may see."""
        rows: QuerySet = HISTORY.all()
        if not request.user.is_staff:
            rows = rows.filter(
                Q(collaboration__blogger=request.user)
                | Q(collaboration__campaign__business=request.user)
            )
        collaboration_id: str = request.query_params.get("collaboration", "")
        if collaboration_id.isdigit():
            rows = rows.filter(collaboration_id=collaboration_id)
        return self.get_drf_response(
            request=request,
            data=rows,
            serializer_class=StatusHistorySerializer,
            many=True,
            paginator=FlexiblePagination(),
        )

    @find_queryset_object_by_query_pk(HISTORY, "History")
    def retrieve(self, request: DRFRequest, *args: Any, **kwargs: Any) -> DRFResponse:
        """GET status-history/<pk>."""
        self.check_object_permissions(request, kwargs["object"])
        return self.get_drf_response(
            request=request,
            data=kwargs["object"],
            serializer_class=StatusHistorySerializer,
        )

    @validate_serializer_data(StatusHistorySerializer)
    def create(self, request: DRFRequest, *args: Any, **kwargs: Any) -> DRFResponse:
        """POST status-history: only an admin."""
        row: CollaborationStatusHistory = kwargs["serializer"].save()
        clear_history(row.collaboration_id)
        return self.get_drf_response(
            request=request,
            data=row,
            serializer_class=StatusHistorySerializer,
            status_code=HTTP_201_CREATED,
        )

    @find_queryset_object_by_query_pk(HISTORY, "History")
    @validate_serializer_data(StatusHistorySerializer)
    def update(self, request: DRFRequest, *args: Any, **kwargs: Any) -> DRFResponse:
        """PUT/PATCH status-history/<pk>: only an admin."""
        self.check_object_permissions(request, kwargs["object"])
        row: CollaborationStatusHistory = kwargs["serializer"].save()
        clear_history(row.collaboration_id)
        return self.get_drf_response(
            request=request, data=row, serializer_class=StatusHistorySerializer
        )

    partial_update = update

    @find_queryset_object_by_query_pk(HISTORY, "History")
    def destroy(self, request: DRFRequest, *args: Any, **kwargs: Any) -> DRFResponse:
        """DELETE status-history/<pk>: only an admin, soft delete."""
        row: CollaborationStatusHistory = kwargs["object"]
        self.check_object_permissions(request, row)
        row.delete()
        clear_history(row.collaboration_id)
        return DRFResponse(status=HTTP_204_NO_CONTENT)
