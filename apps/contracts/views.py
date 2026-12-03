"""API of the contracts app: /api/contracts/v1/..."""

from decimal import Decimal
from typing import Any

from django.core.cache import cache
from django.db import transaction
from django.db.models import Count, F, Q, QuerySet, Sum
from django.utils.translation import gettext as _
from rest_framework.decorators import action
from rest_framework.permissions import BasePermission, IsAuthenticated
from rest_framework.request import Request as DRFRequest
from rest_framework.response import Response as DRFResponse
from rest_framework.status import (
    HTTP_200_OK,
    HTTP_201_CREATED,
    HTTP_204_NO_CONTENT,
    HTTP_400_BAD_REQUEST,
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
from apps.contracts.cache import SUMMARY_TIMEOUT, clear_summary, summary_key
from apps.contracts.models import Contract, ContractItem, ContractStatus
from apps.contracts.permissions import (
    ContractIsDraft,
    IsContractBlogger,
    IsContractBusiness,
    IsContractParticipant,
)
from apps.contracts.serializers import (
    ContractCancelSerializer,
    ContractCreateSerializer,
    ContractDetailSerializer,
    ContractFilterSerializer,
    ContractItemSerializer,
    ContractItemUpdateSerializer,
    ContractListSerializer,
    ContractUpdateSerializer,
)
from apps.contracts.tasks import (
    notify_contract_status_changed,
    recalculate_contract_total,
)
from apps.deliverables.models import Deliverable
from apps.users.permissions import IsBusiness

CONTRACTS: QuerySet = Contract.objects.alive().select_related(
    "collaboration",
    "collaboration__blogger",
    "collaboration__blogger__blogger_profile",
    "collaboration__campaign",
    "collaboration__campaign__business",
    "collaboration__campaign__business__business_profile",
)

# allowed moves: action -> (statuses it starts from, new status)
TRANSITIONS: dict[str, tuple[tuple[str, ...], str]] = {
    "agree": ((ContractStatus.DRAFT,), ContractStatus.AGREED),
    "start": ((ContractStatus.AGREED,), ContractStatus.IN_PROGRESS),
    "complete": ((ContractStatus.IN_PROGRESS,), ContractStatus.COMPLETED),
    "cancel": (
        (ContractStatus.DRAFT, ContractStatus.AGREED, ContractStatus.IN_PROGRESS),
        ContractStatus.CANCELLED,
    ),
}


def mine(user: Any) -> QuerySet:
    """Contracts where the user is one of the two sides."""
    if user.is_staff:
        return CONTRACTS.all()
    return CONTRACTS.filter(
        Q(collaboration__blogger=user) | Q(collaboration__campaign__business=user)
    )


class ContractViewSet(DRFResponseMixin, ViewSet):
    """Contracts between a business and a blogger."""

    def get_permissions(self) -> list[BasePermission]:
        """Each action has its own side of the contract."""
        by_action: dict[str, list[BasePermission]] = {
            "create": [IsAuthenticated(), IsBusiness()],
            "retrieve": [IsContractParticipant()],
            "update": [IsContractBusiness(), ContractIsDraft()],
            "partial_update": [IsContractBusiness(), ContractIsDraft()],
            "destroy": [IsContractBusiness(), ContractIsDraft()],
            "agree": [IsContractBlogger()],
            "start": [IsContractBusiness()],
            "complete": [IsContractBusiness()],
            "cancel": [IsContractParticipant()],
            "summary": [IsContractParticipant()],
        }
        return by_action.get(self.action, [IsAuthenticated()])

    def detail_response(
        self, request: DRFRequest, pk: int, code: int = HTTP_200_OK
    ) -> DRFResponse:
        return self.get_drf_response(
            request=request,
            data=CONTRACTS.get(pk=pk),
            serializer_class=ContractDetailSerializer,
            status_code=code,
        )

    @validate_serializer_data(ContractFilterSerializer)
    def list(self, request: DRFRequest, *args: Any, **kwargs: Any) -> DRFResponse:
        """GET contracts: my contracts, ?status= and ?ordering=."""
        filters: dict[str, Any] = kwargs["validated_data"]
        queryset: QuerySet = mine(request.user)
        if filters.get("status"):
            queryset = queryset.filter(status=filters["status"])
        search: str = (filters.get("search") or "").strip()
        if search:
            queryset = queryset.filter(
                Q(collaboration__campaign__title__icontains=search)
                | Q(collaboration__blogger__full_name__icontains=search)
            )
        queryset = queryset.order_by(filters.get("ordering") or "-created_at", "-id")
        return self.get_drf_response(
            request=request,
            data=queryset,
            serializer_class=ContractListSerializer,
            many=True,
            paginator=FlexiblePagination(),
        )

    @action(methods=("GET",), detail=False, url_path="my", url_name="my")
    def my(self, request: DRFRequest, *args: Any, **kwargs: Any) -> DRFResponse:
        """GET contracts/my: the same list as GET contracts."""
        return self.list(request, *args, **kwargs)

    @find_queryset_object_by_query_pk(CONTRACTS, _("Contract"))
    def retrieve(self, request: DRFRequest, *args: Any, **kwargs: Any) -> DRFResponse:
        """GET contracts/<pk>: both sides can read."""
        self.check_object_permissions(request, kwargs["object"])
        return self.detail_response(request, kwargs["object"].pk)

    @rate_limit(scope="user", limit=5, period="minute")
    @validate_serializer_data(ContractCreateSerializer)
    def create(self, request: DRFRequest, *args: Any, **kwargs: Any) -> DRFResponse:
        """POST contracts: only for an accepted application without a live contract."""
        contract: Contract = kwargs["serializer"].save(status=ContractStatus.DRAFT)
        return self.detail_response(request, contract.pk, HTTP_201_CREATED)

    @find_queryset_object_by_query_pk(CONTRACTS, _("Contract"))
    @validate_serializer_data(ContractUpdateSerializer)
    def update(self, request: DRFRequest, *args: Any, **kwargs: Any) -> DRFResponse:
        """PUT/PATCH contracts/<pk>: the business changes a draft."""
        self.check_object_permissions(request, kwargs["object"])
        contract: Contract = kwargs["serializer"].save()
        clear_summary(contract.pk)
        return self.detail_response(request, contract.pk)

    partial_update = update

    @find_queryset_object_by_query_pk(CONTRACTS, _("Contract"))
    def destroy(self, request: DRFRequest, *args: Any, **kwargs: Any) -> DRFResponse:
        """DELETE contracts/<pk>: soft delete of a draft."""
        contract: Contract = kwargs["object"]
        self.check_object_permissions(request, contract)
        contract.delete()
        clear_summary(contract.pk)
        return DRFResponse(status=HTTP_204_NO_CONTENT)

    # ---------------- Status changes ----------------

    def move(
        self, request: DRFRequest, contract: Contract, name: str, reason: str = ""
    ) -> DRFResponse:
        """Check that the move is allowed, save, notify the other side."""
        allowed_from, new_status = TRANSITIONS[name]
        if contract.status not in allowed_from:
            return DRFResponse(
                data={
                    "detail": _(
                        "You cannot %(action)s a contract with status %(status)s."
                    )
                    % {"action": name, "status": contract.get_status_display()}
                },
                status=HTTP_400_BAD_REQUEST,
            )
        with transaction.atomic():
            contract.status = new_status
            fields: list[str] = ["status", "updated_at"]
            if reason:
                contract.cancel_reason = reason
                fields.append("cancel_reason")
            contract.save(update_fields=fields)
            contract_id, actor_id = contract.pk, request.user.id
            transaction.on_commit(
                lambda: notify_contract_status_changed.delay(contract_id, actor_id)
            )
        clear_summary(contract.pk)
        clear_campaign_numbers(contract.collaboration.campaign_id)
        return self.detail_response(request, contract.pk)

    @action(methods=("POST",), detail=True, url_path="agree", url_name="agree")
    @rate_limit(scope="user", limit=10, period="minute")
    @find_queryset_object_by_query_pk(CONTRACTS, _("Contract"))
    def agree(self, request: DRFRequest, *args: Any, **kwargs: Any) -> DRFResponse:
        """POST contracts/<pk>/agree: the blogger agrees with the draft."""
        self.check_object_permissions(request, kwargs["object"])
        return self.move(request, kwargs["object"], "agree")

    @action(methods=("POST",), detail=True, url_path="start", url_name="start")
    @rate_limit(scope="user", limit=10, period="minute")
    @find_queryset_object_by_query_pk(CONTRACTS, _("Contract"))
    def start(self, request: DRFRequest, *args: Any, **kwargs: Any) -> DRFResponse:
        """POST contracts/<pk>/start: the business starts the work."""
        self.check_object_permissions(request, kwargs["object"])
        return self.move(request, kwargs["object"], "start")

    @action(methods=("POST",), detail=True, url_path="complete", url_name="complete")
    @rate_limit(scope="user", limit=10, period="minute")
    @find_queryset_object_by_query_pk(CONTRACTS, _("Contract"))
    def complete(self, request: DRFRequest, *args: Any, **kwargs: Any) -> DRFResponse:
        """POST contracts/<pk>/complete: only when every post is approved."""
        contract: Contract = kwargs["object"]
        self.check_object_permissions(request, contract)
        posts: QuerySet = Deliverable.objects.alive().filter(contract=contract)
        if not posts.exists():
            return DRFResponse(
                data={"detail": _("The blogger has not submitted any post yet.")},
                status=HTTP_400_BAD_REQUEST,
            )
        if posts.exclude(status=Deliverable.Status.APPROVED).exists():
            return DRFResponse(
                data={"detail": _("Approve all posts before completing the contract.")},
                status=HTTP_400_BAD_REQUEST,
            )
        return self.move(request, contract, "complete")

    @action(methods=("POST",), detail=True, url_path="cancel", url_name="cancel")
    @rate_limit(scope="user", limit=10, period="minute")
    @find_queryset_object_by_query_pk(CONTRACTS, _("Contract"))
    @validate_serializer_data(ContractCancelSerializer)
    def cancel(self, request: DRFRequest, *args: Any, **kwargs: Any) -> DRFResponse:
        """POST contracts/<pk>/cancel: any side, with a reason, before completed."""
        self.check_object_permissions(request, kwargs["object"])
        return self.move(
            request, kwargs["object"], "cancel", kwargs["validated_data"]["reason"]
        )

    @action(methods=("GET",), detail=True, url_path="summary", url_name="summary")
    @find_queryset_object_by_query_pk(CONTRACTS, _("Contract"))
    def summary(self, request: DRFRequest, *args: Any, **kwargs: Any) -> DRFResponse:
        """GET contracts/<pk>/summary: items, their sum and post counters."""
        contract: Contract = kwargs["object"]
        self.check_object_permissions(request, contract)
        key: str = summary_key(contract.pk)
        data: Any = cache.get(key)
        if data is None:
            items: QuerySet = ContractItem.objects.alive().filter(contract=contract)
            items_total: Decimal = items.aggregate(
                total=Sum(F("quantity") * F("price"), default=Decimal("0"))
            )["total"]
            posts: dict[str, Any] = (
                Deliverable.objects.alive()
                .filter(contract=contract)
                .aggregate(
                    submitted=Count("id"),
                    approved=Count("id", filter=Q(status=Deliverable.Status.APPROVED)),
                    needs_changes=Count(
                        "id", filter=Q(status=Deliverable.Status.NEEDS_CHANGES)
                    ),
                    views=Sum("views", default=0),
                    likes=Sum("likes", default=0),
                )
            )
            planned: int = items.aggregate(total=Sum("quantity", default=0))["total"]
            data = {
                "contract": contract.pk,
                "status": contract.status,
                "total_amount": str(contract.total_amount),
                "items_total": str(items_total),
                "items": ContractItemSerializer(items, many=True).data,
                "posts_planned": planned,
                "posts": posts,
                "progress": round(posts["approved"] / planned * 100) if planned else 0,
            }
            cache.set(key, data, SUMMARY_TIMEOUT)
        return DRFResponse(data=data, status=HTTP_200_OK)


ITEMS: QuerySet = ContractItem.objects.alive().select_related(
    "contract", "contract__collaboration", "contract__collaboration__campaign"
)


class ContractItemViewSet(DRFResponseMixin, ViewSet):
    """Items of a contract: changed only while the contract is a draft."""

    def get_permissions(self) -> list[BasePermission]:
        """Read: participants. Write: the business of a draft."""
        if self.action in ("list", "retrieve"):
            return [IsContractParticipant()]
        if self.action == "create":
            return [IsAuthenticated(), IsBusiness()]
        return [IsContractBusiness(), ContractIsDraft()]

    def after_change(self, contract_id: int) -> None:
        """Recount the contract sum and drop the summary cache."""
        transaction.on_commit(lambda: recalculate_contract_total.delay(contract_id))
        clear_summary(contract_id)

    def list(self, request: DRFRequest, *args: Any, **kwargs: Any) -> DRFResponse:
        """GET items?contract=<id>: items of my contracts."""
        items: QuerySet = ITEMS.filter(
            Q(contract__collaboration__blogger=request.user)
            | Q(contract__collaboration__campaign__business=request.user)
        )
        contract_id: str = request.query_params.get("contract", "")
        if contract_id.isdigit():
            items = items.filter(contract_id=contract_id)
        return self.get_drf_response(
            request=request,
            data=items,
            serializer_class=ContractItemSerializer,
            many=True,
            paginator=FlexiblePagination(),
        )

    @find_queryset_object_by_query_pk(ITEMS, _("Item"))
    def retrieve(self, request: DRFRequest, *args: Any, **kwargs: Any) -> DRFResponse:
        """GET items/<pk>."""
        self.check_object_permissions(request, kwargs["object"])
        return self.get_drf_response(
            request=request,
            data=kwargs["object"],
            serializer_class=ContractItemSerializer,
        )

    @validate_serializer_data(ContractItemSerializer)
    def create(self, request: DRFRequest, *args: Any, **kwargs: Any) -> DRFResponse:
        """POST items: {contract, content_type, quantity, price}."""
        item: ContractItem = kwargs["serializer"].save()
        self.after_change(item.contract_id)
        return self.get_drf_response(
            request=request,
            data=item,
            serializer_class=ContractItemSerializer,
            status_code=HTTP_201_CREATED,
        )

    @find_queryset_object_by_query_pk(ITEMS, _("Item"))
    @validate_serializer_data(ContractItemUpdateSerializer)
    def update(self, request: DRFRequest, *args: Any, **kwargs: Any) -> DRFResponse:
        """PUT/PATCH items/<pk>."""
        self.check_object_permissions(request, kwargs["object"])
        item: ContractItem = kwargs["serializer"].save()
        self.after_change(item.contract_id)
        return self.get_drf_response(
            request=request, data=item, serializer_class=ContractItemSerializer
        )

    partial_update = update

    @find_queryset_object_by_query_pk(ITEMS, _("Item"))
    def destroy(self, request: DRFRequest, *args: Any, **kwargs: Any) -> DRFResponse:
        """DELETE items/<pk>: soft delete."""
        item: ContractItem = kwargs["object"]
        self.check_object_permissions(request, item)
        item.delete()
        self.after_change(item.contract_id)
        return DRFResponse(status=HTTP_204_NO_CONTENT)
