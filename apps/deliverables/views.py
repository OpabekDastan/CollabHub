"""ViewSets of the deliverables app: posts, reviews, snapshots and analytics."""

from decimal import Decimal
from typing import Any

from django.core.cache import cache
from django.db import transaction
from django.db.models import Avg, Count, F, Q, QuerySet, Sum, Window
from django.db.models.functions import Lag
from django.utils.translation import gettext as _
from rest_framework.decorators import action
from rest_framework.permissions import BasePermission, IsAdminUser, IsAuthenticated
from rest_framework.request import Request as DRFRequest
from rest_framework.response import Response as DRFResponse
from rest_framework.status import HTTP_200_OK, HTTP_201_CREATED, HTTP_204_NO_CONTENT
from rest_framework.viewsets import ViewSet

from apps.abstracts.decorators import (
    find_queryset_object_by_query_pk,
    validate_serializer_data,
)
from apps.abstracts.mixins import DRFResponseMixin
from apps.abstracts.pagination import FlexiblePagination
from apps.abstracts.ratelimit import rate_limit
from apps.campaigns.cache import clear_campaign_numbers
from apps.contracts.cache import clear_summary
from apps.contracts.models import Contract
from apps.contracts.permissions import IsContractParticipant
from apps.deliverables.cache import (
    ANALYTICS_TIMEOUT,
    blogger_key,
    clear_analytics,
    contract_key,
)
from apps.deliverables.models import Deliverable, DeliverableStatsSnapshot, Review
from apps.deliverables.permissions import (
    CanViewContractAnalytics,
    IsContractBusinessOfDeliverable,
    IsDeliverableBlogger,
    IsReviewAuthor,
)
from apps.deliverables.serializers import (
    DeliverableApproveSerializer,
    DeliverableCreateSerializer,
    DeliverableDetailSerializer,
    DeliverableGrowthSerializer,
    DeliverableListSerializer,
    DeliverableRequestChangeSerializer,
    DeliverableUpdateSerializer,
    ReviewCreateSerializer,
    ReviewListSerializer,
    ReviewUpdateSerializer,
    SnapshotSerializer,
)
from apps.deliverables.tasks import (
    notify_blogger_decision,
    notify_business_deliverable_submitted,
)
from apps.users.models import CustomUser
from apps.users.permissions import IsBlogger


def contract_participant(user: Any, contract_path: str) -> Q:
    """Condition: the user is the blogger or the business of the contract.

    contract_path is the way from the model to the contract:
    "contract" for Deliverable, "deliverable__contract" for snapshots.
    """
    return Q(**{f"{contract_path}__collaboration__blogger": user}) | Q(
        **{f"{contract_path}__collaboration__campaign__business": user}
    )


DELIVERABLES: QuerySet = Deliverable.objects.alive().select_related(
    "contract",
    "contract__collaboration",
    "contract__collaboration__campaign",
    "contract__collaboration__blogger",
)


def after_post_change(deliverable: Deliverable) -> None:
    """Drop every cache that counts posts of this contract."""
    collaboration: Any = deliverable.contract.collaboration
    clear_analytics(deliverable.contract_id, collaboration.blogger_id)
    clear_summary(deliverable.contract_id)
    clear_campaign_numbers(collaboration.campaign_id)


class DeliverableViewSet(DRFResponseMixin, ViewSet):
    """Posts of bloggers under contracts."""

    queryset = DELIVERABLES

    def get_permissions(self) -> list[BasePermission]:
        """Blogger submits and fixes; business approves; both sides read."""
        by_action: dict[str, list[BasePermission]] = {
            "create": [IsAuthenticated(), IsBlogger()],
            "retrieve": [IsContractParticipant()],
            "update": [IsDeliverableBlogger()],
            "partial_update": [IsDeliverableBlogger()],
            "destroy": [IsDeliverableBlogger()],
            "approve": [IsContractBusinessOfDeliverable()],
            "request_changes": [IsContractBusinessOfDeliverable()],
            "growth": [IsContractParticipant()],
        }
        return by_action.get(self.action, [IsAuthenticated()])

    def list(self, request: DRFRequest, *args: Any, **kwargs: Any) -> DRFResponse:
        """GET /deliverables?contract=&status=: posts of my contracts."""
        deliverables: QuerySet[Deliverable] = self.queryset.filter(
            contract_participant(request.user, "contract")
        )
        status: str | None = request.query_params.get("status")
        if status:
            deliverables = deliverables.filter(status=status)
        contract_id: str = request.query_params.get("contract", "")
        if contract_id.isdigit():
            deliverables = deliverables.filter(contract_id=contract_id)
        return self.get_drf_response(
            request=request,
            data=deliverables,
            serializer_class=DeliverableListSerializer,
            many=True,
            paginator=FlexiblePagination(),
        )

    @validate_serializer_data(serializer_class=DeliverableCreateSerializer)
    def create(self, request: DRFRequest, *args: Any, **kwargs: Any) -> DRFResponse:
        """POST /deliverables: the blogger submits a post."""
        deliverable: Deliverable = kwargs["serializer"].save()
        after_post_change(deliverable)
        transaction.on_commit(
            lambda: notify_business_deliverable_submitted.delay(deliverable.pk)
        )
        return self.get_drf_response(
            request=request,
            data=deliverable,
            serializer_class=DeliverableDetailSerializer,
            status_code=HTTP_201_CREATED,
        )

    @find_queryset_object_by_query_pk(queryset=DELIVERABLES, entity_name="Deliverable")
    def retrieve(self, request: DRFRequest, *args: Any, **kwargs: Any) -> DRFResponse:
        """GET /deliverables/<pk>: one post."""
        self.check_object_permissions(request, kwargs["object"])
        return self.get_drf_response(
            request=request,
            data=kwargs["object"],
            serializer_class=DeliverableDetailSerializer,
        )

    @find_queryset_object_by_query_pk(queryset=DELIVERABLES, entity_name="Deliverable")
    @validate_serializer_data(serializer_class=DeliverableUpdateSerializer)
    def update(self, request: DRFRequest, *args: Any, **kwargs: Any) -> DRFResponse:
        """PUT and PATCH /deliverables/<pk>: the blogger changes the post."""
        deliverable: Deliverable = kwargs["object"]
        self.check_object_permissions(request, deliverable)
        # the blogger fixed the post -> the business must check it again
        if deliverable.status == Deliverable.Status.NEEDS_CHANGES:
            kwargs["serializer"].save(status=Deliverable.Status.SUBMITTED)
        else:
            kwargs["serializer"].save()
        after_post_change(deliverable)
        return self.get_drf_response(
            request=request,
            data=deliverable,
            serializer_class=DeliverableDetailSerializer,
        )

    partial_update = update

    @find_queryset_object_by_query_pk(queryset=DELIVERABLES, entity_name="Deliverable")
    def destroy(self, request: DRFRequest, *args: Any, **kwargs: Any) -> DRFResponse:
        """DELETE /deliverables/<pk>: soft delete of a post that is not approved."""
        deliverable: Deliverable = kwargs["object"]
        self.check_object_permissions(request, deliverable)
        if deliverable.status == Deliverable.Status.APPROVED:
            return DRFResponse(
                data={"detail": _("An approved post cannot be deleted.")},
                status=400,
            )
        deliverable.delete()
        after_post_change(deliverable)
        return DRFResponse(status=HTTP_204_NO_CONTENT)

    def decide(
        self, request: DRFRequest, deliverable: Deliverable, status: str, comment: str
    ) -> DRFResponse:
        """Save the decision of the business and tell the blogger."""
        deliverable.status = status
        deliverable.business_comment = comment
        deliverable.save(update_fields=["status", "business_comment", "updated_at"])
        after_post_change(deliverable)
        transaction.on_commit(lambda: notify_blogger_decision.delay(deliverable.pk))
        return self.get_drf_response(
            request=request,
            data=deliverable,
            serializer_class=DeliverableDetailSerializer,
        )

    @action(methods=("POST",), detail=True, url_path="approve", url_name="approve")
    @find_queryset_object_by_query_pk(queryset=DELIVERABLES, entity_name="Deliverable")
    @validate_serializer_data(serializer_class=DeliverableApproveSerializer)
    def approve(self, request: DRFRequest, *args: Any, **kwargs: Any) -> DRFResponse:
        """POST /deliverables/<pk>/approve: the business accepts the post."""
        self.check_object_permissions(request, kwargs["object"])
        return self.decide(
            request,
            kwargs["object"],
            Deliverable.Status.APPROVED,
            kwargs["validated_data"]["comment"],
        )

    @action(
        methods=("POST",),
        detail=True,
        url_path="request-changes",
        url_name="request-changes",
    )
    @find_queryset_object_by_query_pk(queryset=DELIVERABLES, entity_name="Deliverable")
    @validate_serializer_data(serializer_class=DeliverableRequestChangeSerializer)
    def request_changes(
        self, request: DRFRequest, *args: Any, **kwargs: Any
    ) -> DRFResponse:
        """POST /deliverables/<pk>/request-changes: send the post back."""
        self.check_object_permissions(request, kwargs["object"])
        return self.decide(
            request,
            kwargs["object"],
            Deliverable.Status.NEEDS_CHANGES,
            kwargs["validated_data"]["comment"],
        )

    @action(methods=("GET",), detail=True, url_path="growth", url_name="growth")
    @rate_limit(scope="user_or_ip", limit=30, period="minute")
    @find_queryset_object_by_query_pk(queryset=DELIVERABLES, entity_name="Deliverable")
    def growth(self, request: DRFRequest, *args: Any, **kwargs: Any) -> DRFResponse:
        """GET /deliverables/<pk>/growth: numbers of the post by day."""
        deliverable: Deliverable = kwargs["object"]
        self.check_object_permissions(request, deliverable)
        by_day: QuerySet[DeliverableStatsSnapshot] = (
            deliverable.snapshots.filter(deleted_at__isnull=True)
            .annotate(
                # today minus the day before (LAG in SQL)
                views_gain=F("views")
                - Window(expression=Lag("views"), order_by=F("date").asc()),
                likes_gain=F("likes")
                - Window(expression=Lag("likes"), order_by=F("date").asc()),
            )
            .order_by("date")
        )
        return self.get_drf_response(
            request=request,
            data=by_day,
            serializer_class=DeliverableGrowthSerializer,
            many=True,
        )


REVIEWS: QuerySet = Review.objects.alive().select_related("author", "target")


class ReviewViewSet(DRFResponseMixin, ViewSet):
    """Reviews after a completed contract."""

    queryset = REVIEWS

    def get_permissions(self) -> list[BasePermission]:
        """Only the author changes or deletes a review."""
        if self.action in ("update", "partial_update", "destroy"):
            return [IsReviewAuthor()]
        return [IsAuthenticated()]

    def list(self, request: DRFRequest, *args: Any, **kwargs: Any) -> DRFResponse:
        """GET /reviews?about=<user_id>: mine, or public reviews about a user."""
        user: Any = request.user
        about: str = request.query_params.get("about", "")
        if about.isdigit():
            reviews: QuerySet[Review] = self.queryset.filter(target_id=about)
        else:
            reviews = self.queryset.filter(Q(author=user) | Q(target=user))
        return self.get_drf_response(
            request=request,
            data=reviews,
            serializer_class=ReviewListSerializer,
            many=True,
            paginator=FlexiblePagination(),
        )

    @rate_limit(scope="user", limit=3, period="minute")
    @validate_serializer_data(serializer_class=ReviewCreateSerializer)
    def create(self, request: DRFRequest, *args: Any, **kwargs: Any) -> DRFResponse:
        """POST /reviews: author and target are set by the serializer."""
        review: Review = kwargs["serializer"].save()
        clear_analytics(review.contract_id, review.contract.collaboration.blogger_id)
        return self.get_drf_response(
            request=request,
            data=review,
            serializer_class=ReviewListSerializer,
            status_code=HTTP_201_CREATED,
        )

    @find_queryset_object_by_query_pk(queryset=REVIEWS, entity_name="Review")
    def retrieve(self, request: DRFRequest, *args: Any, **kwargs: Any) -> DRFResponse:
        """GET /reviews/<pk>: one review."""
        return self.get_drf_response(
            request=request,
            data=kwargs["object"],
            serializer_class=ReviewListSerializer,
        )

    @find_queryset_object_by_query_pk(queryset=REVIEWS, entity_name="Review")
    @validate_serializer_data(serializer_class=ReviewUpdateSerializer)
    def update(self, request: DRFRequest, *args: Any, **kwargs: Any) -> DRFResponse:
        """PUT and PATCH /reviews/<pk>: the author changes the review."""
        self.check_object_permissions(request, kwargs["object"])
        review: Review = kwargs["serializer"].save()
        clear_analytics(review.contract_id, review.contract.collaboration.blogger_id)
        return self.get_drf_response(
            request=request,
            data=review,
            serializer_class=ReviewListSerializer,
        )

    partial_update = update

    @find_queryset_object_by_query_pk(queryset=REVIEWS, entity_name="Review")
    def destroy(self, request: DRFRequest, *args: Any, **kwargs: Any) -> DRFResponse:
        """DELETE /reviews/<pk>: soft delete of a review."""
        review: Review = kwargs["object"]
        self.check_object_permissions(request, review)
        review.delete()
        clear_analytics(review.contract_id, review.contract.collaboration.blogger_id)
        return DRFResponse(status=HTTP_204_NO_CONTENT)


class SnapshotViewSet(DRFResponseMixin, ViewSet):
    """Daily statistics of posts: participants read, only the admin changes."""

    queryset = DeliverableStatsSnapshot.objects.alive()

    def get_permissions(self) -> list[BasePermission]:
        """Read: any logged-in user. Create, change, delete: only the admin."""
        if self.action in ("list", "retrieve"):
            return [IsAuthenticated()]
        return [IsAdminUser()]

    def list(self, request: DRFRequest, *args: Any, **kwargs: Any) -> DRFResponse:
        """GET /snapshots?deliverable=<id>: snapshots of my posts."""
        snapshots: QuerySet[DeliverableStatsSnapshot] = self.queryset.filter(
            contract_participant(request.user, "deliverable__contract")
        )
        deliverable_id: str | None = request.query_params.get("deliverable")
        if deliverable_id and deliverable_id.isdigit():
            snapshots = snapshots.filter(deliverable_id=deliverable_id)
        return self.get_drf_response(
            request=request,
            data=snapshots,
            serializer_class=SnapshotSerializer,
            many=True,
            paginator=FlexiblePagination(),
        )

    @validate_serializer_data(serializer_class=SnapshotSerializer)
    def create(self, request: DRFRequest, *args: Any, **kwargs: Any) -> DRFResponse:
        """POST /snapshots: only the admin (the nightly task creates them)."""
        snapshot: DeliverableStatsSnapshot = kwargs["serializer"].save()
        return self.get_drf_response(
            request=request,
            data=snapshot,
            serializer_class=SnapshotSerializer,
            status_code=HTTP_201_CREATED,
        )

    @find_queryset_object_by_query_pk(queryset=queryset, entity_name="Snapshot")
    def retrieve(self, request: DRFRequest, *args: Any, **kwargs: Any) -> DRFResponse:
        """GET /snapshots/<pk>: one snapshot."""
        return self.get_drf_response(
            request=request,
            data=kwargs["object"],
            serializer_class=SnapshotSerializer,
        )

    @find_queryset_object_by_query_pk(queryset=queryset, entity_name="Snapshot")
    @validate_serializer_data(serializer_class=SnapshotSerializer)
    def update(self, request: DRFRequest, *args: Any, **kwargs: Any) -> DRFResponse:
        """PUT and PATCH /snapshots/<pk>: only the admin."""
        snapshot: DeliverableStatsSnapshot = kwargs["serializer"].save()
        return self.get_drf_response(
            request=request,
            data=snapshot,
            serializer_class=SnapshotSerializer,
        )

    partial_update = update

    @find_queryset_object_by_query_pk(queryset=queryset, entity_name="Snapshot")
    def destroy(self, request: DRFRequest, *args: Any, **kwargs: Any) -> DRFResponse:
        """DELETE /snapshots/<pk>: only the admin, soft delete."""
        kwargs["object"].delete()
        return DRFResponse(status=HTTP_204_NO_CONTENT)


CONTRACTS: QuerySet = Contract.objects.alive().select_related(
    "collaboration", "collaboration__campaign"
)


class ContractAnalyticsViewSet(DRFResponseMixin, ViewSet):
    """Analytics of one contract: SUM, COUNT in SQL, cached 10 minutes."""

    permission_classes = (IsAuthenticated, CanViewContractAnalytics)

    @rate_limit(scope="user", limit=20, period="minute")
    @find_queryset_object_by_query_pk(queryset=CONTRACTS, entity_name="Contract")
    def retrieve(self, request: DRFRequest, *args: Any, **kwargs: Any) -> DRFResponse:
        """GET analytics/contracts/<contract_id>: posts, views, engagement, CPM."""
        contract: Contract = kwargs["object"]
        self.check_object_permissions(request, contract)
        key: str = contract_key(contract.pk)
        data: Any = cache.get(key)
        if data is None:
            totals: dict[str, Any] = (
                Deliverable.objects.alive()
                .filter(contract=contract)
                .aggregate(
                    submitted=Count("id"),
                    approved=Count("id", filter=Q(status=Deliverable.Status.APPROVED)),
                    views=Sum("views", default=0),
                    likes=Sum("likes", default=0),
                    comments=Sum("comments", default=0),
                )
            )
            views: int = totals["views"]
            amount: Decimal = contract.total_amount
            data = {
                "contract": contract.pk,
                **totals,
                "engagement_rate": (
                    round((totals["likes"] + totals["comments"]) / views * 100, 2)
                    if views
                    else None
                ),
                "cost_per_1000_views": (
                    str(round(amount / views * 1000, 2)) if views else None
                ),
            }
            cache.set(key, data, ANALYTICS_TIMEOUT)
        return DRFResponse(data=data, status=HTTP_200_OK)


class BloggerAnalyticsViewSet(DRFResponseMixin, ViewSet):
    """Public numbers of a blogger: rating and average engagement."""

    permission_classes = (IsAuthenticated,)

    @rate_limit(scope="user", limit=20, period="minute")
    def retrieve(
        self, request: DRFRequest, pk: str, *args: Any, **kwargs: Any
    ) -> DRFResponse:
        """GET analytics/bloggers/<user_id>."""
        if (
            not str(pk).isdigit()
            or not CustomUser.objects.alive().filter(pk=pk).exists()
        ):
            return DRFResponse(data={"detail": _("Blogger was not found.")}, status=404)
        key: str = blogger_key(int(pk))
        data: Any = cache.get(key)
        if data is None:
            reviews: dict[str, Any] = (
                Review.objects.alive()
                .filter(target_id=pk)
                .aggregate(avg_rating=Avg("rating"), reviews=Count("id"))
            )
            posts: dict[str, Any] = (
                Deliverable.objects.alive()
                .filter(contract__collaboration__blogger_id=pk)
                .aggregate(
                    posts=Count("id"),
                    views=Sum("views", default=0),
                    likes=Sum("likes", default=0),
                    comments=Sum("comments", default=0),
                )
            )
            views: int = posts["views"]
            data = {
                "blogger": int(pk),
                **reviews,
                **posts,
                "avg_engagement_rate": (
                    round((posts["likes"] + posts["comments"]) / views * 100, 2)
                    if views
                    else None
                ),
            }
            cache.set(key, data, ANALYTICS_TIMEOUT)
        return DRFResponse(data=data, status=HTTP_200_OK)
