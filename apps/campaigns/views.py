"""API of the campaigns app: /api/campaigns/v1/..."""

from decimal import Decimal
from typing import Any

from django.core.cache import cache
from django.db import transaction
from django.db.models import (
    Avg,
    Count,
    F,
    Prefetch,
    Q,
    QuerySet,
    Sum,
)
from django.utils.translation import gettext as _
from rest_framework.decorators import action
from rest_framework.permissions import AllowAny, BasePermission, IsAuthenticated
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
from apps.campaigns.cache import (
    ACTIVE_LIST_TIMEOUT,
    STATS_TIMEOUT,
    active_list_key,
    analytics_key,
    clear_active_lists,
    clear_campaign_numbers,
    stats_key,
)
from apps.campaigns.models import Campaign, CampaignStatus, SavedCampaign
from apps.campaigns.permissions import (
    CampaignIsEditable,
    CanViewCampaign,
    IsCampaignOwner,
)
from apps.campaigns.serializers import (
    CampaignCreateSerializer,
    CampaignDetailSerializer,
    CampaignFilterSerializer,
    CampaignListSerializer,
    CampaignUpdateSerializer,
    SavedCampaignCreateSerializer,
    SavedCampaignSerializer,
    SavedCampaignUpdateSerializer,
)
from apps.campaigns.tasks import notify_niche_bloggers
from apps.collaborations.models import Collaboration, CollaborationStatus
from apps.contracts.models import Contract, ContractStatus
from apps.deliverables.models import Deliverable, Review
from apps.users.models import BloggerProfile, Niche, SocialAccount, UserRole
from apps.users.permissions import IsBusiness
from apps.users.serializers import BloggerProfileListSerializer

RECOMMENDED_LIMIT = 10
TOP_POSTS_LIMIT = 3

CAMPAIGNS: QuerySet = (
    Campaign.objects.alive()
    .select_related("niche", "business", "business__business_profile")
    .annotate(
        applications_count=Count(
            "collaborations",
            filter=Q(collaborations__deleted_at__isnull=True),
            distinct=True,
        ),
        saved_count=Count(
            "saved_by",
            filter=Q(saved_by__deleted_at__isnull=True),
            distinct=True,
        ),
    )
)


def apply_campaign_filters(queryset: QuerySet, filters: dict[str, Any]) -> QuerySet:
    """Search, filters and ordering on the database level (SQL WHERE / ORDER BY)."""
    search: str = (filters.get("search") or "").strip()
    if search:
        queryset = queryset.filter(
            Q(title__icontains=search)
            | Q(description__icontains=search)
            | Q(business__business_profile__company_name__icontains=search)
            | Q(niche__name__icontains=search)
        )
    if filters.get("niche"):
        queryset = queryset.filter(niche_id=filters["niche"])
    if filters.get("platform"):
        queryset = queryset.filter(platform=filters["platform"])
    if filters.get("status"):
        queryset = queryset.filter(status=filters["status"])
    if filters.get("budget_min") is not None:
        queryset = queryset.filter(budget__gte=filters["budget_min"])
    if filters.get("budget_max") is not None:
        queryset = queryset.filter(budget__lte=filters["budget_max"])
    if filters.get("start_from"):
        queryset = queryset.filter(start_date__gte=filters["start_from"])
    if filters.get("end_to"):
        queryset = queryset.filter(end_date__lte=filters["end_to"])
    if filters.get("city"):
        queryset = queryset.filter(
            business__business_profile__city__iexact=filters["city"].strip()
        )
    ordering: str = filters.get("ordering") or "-created_at"
    return queryset.order_by(ordering, "-id")


class CampaignViewSet(DRFResponseMixin, ViewSet):
    """Campaigns: public list, CRUD for businesses, stats and analytics."""

    def get_permissions(self) -> list[BasePermission]:
        """Guests read active campaigns; businesses write their own."""
        by_action: dict[str, list[BasePermission]] = {
            "list": [AllowAny()],
            "retrieve": [CanViewCampaign()],
            "create": [IsAuthenticated(), IsBusiness()],
            "update": [IsAuthenticated(), IsCampaignOwner(), CampaignIsEditable()],
            "partial_update": [
                IsAuthenticated(),
                IsCampaignOwner(),
                CampaignIsEditable(),
            ],
            "destroy": [IsAuthenticated(), IsCampaignOwner()],
            "activate": [IsAuthenticated(), IsCampaignOwner(), CampaignIsEditable()],
            "close": [IsAuthenticated(), IsCampaignOwner(), CampaignIsEditable()],
            "my": [IsAuthenticated(), IsBusiness()],
            "stats": [IsAuthenticated(), IsCampaignOwner()],
            "analytics": [IsAuthenticated(), IsCampaignOwner()],
            "recommended_bloggers": [IsAuthenticated(), IsCampaignOwner()],
            "dashboard": [IsAuthenticated()],
            "meta": [AllowAny()],
        }
        return by_action.get(self.action, [IsAuthenticated()])

    def visible_for(self, user: Any) -> QuerySet:
        """Admin: all. Business: active + own. Blogger and guest: only active."""
        if user and user.is_authenticated and user.is_staff:
            return CAMPAIGNS.all()
        if user and user.is_authenticated and user.role == UserRole.BUSINESS:
            return CAMPAIGNS.filter(Q(status=CampaignStatus.ACTIVE) | Q(business=user))
        return CAMPAIGNS.filter(status=CampaignStatus.ACTIVE)

    def is_public_view(self, user: Any) -> bool:
        """Guests and bloggers see the same list, so it can be cached."""
        return not (user and user.is_authenticated) or user.role == UserRole.BLOGGER

    # ---------------- CRUD ----------------

    @validate_serializer_data(CampaignFilterSerializer)
    def list(self, request: DRFRequest, *args: Any, **kwargs: Any) -> DRFResponse:
        """GET campaigns: search, 8 filters, ordering and pagination in the URL."""
        use_cache: bool = self.is_public_view(request.user)
        key: str = active_list_key(request.query_params)
        if use_cache:
            cached: Any = cache.get(key)
            if cached is not None:
                return DRFResponse(data=cached, status=HTTP_200_OK)

        queryset: QuerySet = apply_campaign_filters(
            self.visible_for(request.user), kwargs["validated_data"]
        )
        response: DRFResponse = self.get_drf_response(
            request=request,
            data=queryset,
            serializer_class=CampaignListSerializer,
            many=True,
            paginator=FlexiblePagination(),
        )
        if use_cache:
            cache.set(key, response.data, ACTIVE_LIST_TIMEOUT)
        return response

    @find_queryset_object_by_query_pk(CAMPAIGNS, _("Campaign"))
    def retrieve(self, request: DRFRequest, *args: Any, **kwargs: Any) -> DRFResponse:
        """GET campaigns/<pk>: one campaign (active ones are public)."""
        campaign: Campaign = kwargs["object"]
        self.check_object_permissions(request, campaign)
        return self.get_drf_response(
            request=request,
            data=campaign,
            serializer_class=CampaignDetailSerializer,
        )

    @rate_limit(scope="user", limit=5, period="minute")
    @validate_serializer_data(CampaignCreateSerializer)
    def create(self, request: DRFRequest, *args: Any, **kwargs: Any) -> DRFResponse:
        """POST campaigns: the owner is taken from the token, status is draft."""
        campaign: Campaign = kwargs["serializer"].save(
            business=request.user, status=CampaignStatus.DRAFT
        )
        clear_active_lists()
        return self.get_drf_response(
            request=request,
            data=CAMPAIGNS.get(pk=campaign.pk),
            serializer_class=CampaignDetailSerializer,
            status_code=HTTP_201_CREATED,
        )

    @find_queryset_object_by_query_pk(CAMPAIGNS, _("Campaign"))
    @validate_serializer_data(CampaignUpdateSerializer)
    def update(self, request: DRFRequest, *args: Any, **kwargs: Any) -> DRFResponse:
        """PUT/PATCH campaigns/<pk>: the owner changes a campaign that is open."""
        self.check_object_permissions(request, kwargs["object"])
        campaign: Campaign = kwargs["serializer"].save()
        clear_campaign_numbers(campaign.pk)
        return self.get_drf_response(
            request=request,
            data=CAMPAIGNS.get(pk=campaign.pk),
            serializer_class=CampaignDetailSerializer,
        )

    partial_update = update

    @find_queryset_object_by_query_pk(CAMPAIGNS, _("Campaign"))
    def destroy(self, request: DRFRequest, *args: Any, **kwargs: Any) -> DRFResponse:
        """DELETE campaigns/<pk>: soft delete if no contract was made."""
        campaign: Campaign = kwargs["object"]
        self.check_object_permissions(request, campaign)
        has_contracts: bool = (
            Contract.objects.alive()
            .filter(collaboration__campaign=campaign)
            .exclude(status=ContractStatus.CANCELLED)
            .exists()
        )
        if has_contracts:
            return DRFResponse(
                data={
                    "detail": _(
                        "This campaign has contracts. Close it instead of deleting."
                    )
                },
                status=HTTP_400_BAD_REQUEST,
            )
        campaign.delete()
        SavedCampaign.objects.alive().filter(campaign=campaign).update(
            deleted_at=campaign.deleted_at
        )
        clear_campaign_numbers(campaign.pk)
        return DRFResponse(status=HTTP_204_NO_CONTENT)

    # ---------------- Own endpoints ----------------

    @action(methods=("POST",), detail=True, url_path="activate", url_name="activate")
    @find_queryset_object_by_query_pk(CAMPAIGNS, _("Campaign"))
    def activate(self, request: DRFRequest, *args: Any, **kwargs: Any) -> DRFResponse:
        """POST campaigns/<pk>/activate: a draft with a future end date goes live."""
        campaign: Campaign = kwargs["object"]
        self.check_object_permissions(request, campaign)
        if campaign.status != CampaignStatus.DRAFT:
            return DRFResponse(
                data={"detail": _("Only a draft can be activated.")},
                status=HTTP_400_BAD_REQUEST,
            )
        if campaign.days_left < 0:
            return DRFResponse(
                data={"detail": _("The end date has passed. Change it first.")},
                status=HTTP_400_BAD_REQUEST,
            )
        with transaction.atomic():
            campaign.status = CampaignStatus.ACTIVE
            campaign.save(update_fields=["status", "updated_at"])
            transaction.on_commit(lambda: notify_niche_bloggers.delay(campaign.pk))
        clear_campaign_numbers(campaign.pk)
        return self.get_drf_response(
            request=request,
            data=CAMPAIGNS.get(pk=campaign.pk),
            serializer_class=CampaignDetailSerializer,
        )

    @action(methods=("POST",), detail=True, url_path="close", url_name="close")
    @find_queryset_object_by_query_pk(CAMPAIGNS, _("Campaign"))
    def close(self, request: DRFRequest, *args: Any, **kwargs: Any) -> DRFResponse:
        """POST campaigns/<pk>/close: stop taking applications."""
        campaign: Campaign = kwargs["object"]
        self.check_object_permissions(request, campaign)
        campaign.status = CampaignStatus.CLOSED
        campaign.save(update_fields=["status", "updated_at"])
        clear_campaign_numbers(campaign.pk)
        return self.get_drf_response(
            request=request,
            data=CAMPAIGNS.get(pk=campaign.pk),
            serializer_class=CampaignDetailSerializer,
        )

    @action(methods=("GET",), detail=False, url_path="my", url_name="my")
    @validate_serializer_data(CampaignFilterSerializer)
    def my(self, request: DRFRequest, *args: Any, **kwargs: Any) -> DRFResponse:
        """GET campaigns/my: all campaigns of the business, any status."""
        queryset: QuerySet = apply_campaign_filters(
            CAMPAIGNS.filter(business=request.user), kwargs["validated_data"]
        )
        return self.get_drf_response(
            request=request,
            data=queryset,
            serializer_class=CampaignListSerializer,
            many=True,
            paginator=FlexiblePagination(),
        )

    @action(methods=("GET",), detail=True, url_path="stats", url_name="stats")
    @find_queryset_object_by_query_pk(CAMPAIGNS, _("Campaign"))
    def stats(self, request: DRFRequest, *args: Any, **kwargs: Any) -> DRFResponse:
        """GET campaigns/<pk>/stats: applications by status in one SQL query."""
        campaign: Campaign = kwargs["object"]
        self.check_object_permissions(request, campaign)
        key: str = stats_key(campaign.pk)
        data: Any = cache.get(key)
        if data is None:
            data = (
                Collaboration.objects.alive()
                .filter(campaign=campaign)
                .aggregate(
                    total=Count("id"),
                    **{
                        status: Count("id", filter=Q(status=status))
                        for status in CollaborationStatus.values
                    },
                    avg_offered_price=Avg("offered_price"),
                )
            )
            data["campaign"] = campaign.pk
            cache.set(key, data, STATS_TIMEOUT)
        return DRFResponse(data=data, status=HTTP_200_OK)

    @action(
        methods=("GET",),
        detail=True,
        url_path="recommended-bloggers",
        url_name="recommended-bloggers",
    )
    @rate_limit(scope="user_or_ip", limit=20, period="minute")
    @find_queryset_object_by_query_pk(CAMPAIGNS, _("Campaign"))
    def recommended_bloggers(
        self, request: DRFRequest, *args: Any, **kwargs: Any
    ) -> DRFResponse:
        """GET campaigns/<pk>/recommended-bloggers: niche match, price <= budget."""
        campaign: Campaign = kwargs["object"]
        self.check_object_permissions(request, campaign)
        bloggers: QuerySet = (
            BloggerProfile.objects.alive()
            .filter(niches=campaign.niche, price_per_post__lte=campaign.budget)
            .exclude(
                user__collaborations__campaign=campaign,
                user__collaborations__deleted_at__isnull=True,
            )
            .prefetch_related(
                Prefetch("niches", queryset=Niche.objects.alive()),
                Prefetch("social_accounts", queryset=SocialAccount.objects.alive()),
            )
            .annotate(
                followers_total=Sum(
                    "social_accounts__followers_count",
                    filter=Q(social_accounts__deleted_at__isnull=True),
                    default=0,
                )
            )
            .order_by("-followers_total", "price_per_post")
            .distinct()[:RECOMMENDED_LIMIT]
        )
        return self.get_drf_response(
            request=request,
            data=bloggers,
            serializer_class=BloggerProfileListSerializer,
            many=True,
        )

    @action(methods=("GET",), detail=True, url_path="analytics", url_name="analytics")
    @rate_limit(scope="user", limit=20, period="minute")
    @find_queryset_object_by_query_pk(CAMPAIGNS, _("Campaign"))
    def analytics(self, request: DRFRequest, *args: Any, **kwargs: Any) -> DRFResponse:
        """GET campaigns/<pk>/analytics: posts of all contracts of the campaign."""
        campaign: Campaign = kwargs["object"]
        self.check_object_permissions(request, campaign)
        key: str = analytics_key(campaign.pk)
        data: Any = cache.get(key)
        if data is None:
            posts: QuerySet = Deliverable.objects.alive().filter(
                contract__collaboration__campaign=campaign,
                contract__deleted_at__isnull=True,
            )
            totals: dict[str, Any] = posts.aggregate(
                posts=Count("id"),
                approved=Count("id", filter=Q(status=Deliverable.Status.APPROVED)),
                views=Sum("views", default=0),
                likes=Sum("likes", default=0),
                comments=Sum("comments", default=0),
            )
            spent: Decimal = (
                Contract.objects.alive()
                .filter(
                    collaboration__campaign=campaign,
                    status__in=(ContractStatus.IN_PROGRESS, ContractStatus.COMPLETED),
                )
                .aggregate(total=Sum("total_amount", default=Decimal("0")))["total"]
            )
            views: int = totals["views"] or 0
            top_posts: list[dict[str, Any]] = list(
                posts.annotate(engagement_total=F("likes") + F("comments"))
                .order_by("-engagement_total")
                .values(
                    "id", "post_url", "views", "likes", "comments", "engagement_total"
                )[:TOP_POSTS_LIMIT]
            )
            data = {
                **totals,
                "spent": str(spent),
                "budget": str(campaign.budget),
                "cost_per_1000_views": (
                    str(round(spent / views * 1000, 2)) if views else None
                ),
                "engagement_rate": (
                    round((totals["likes"] + totals["comments"]) / views * 100, 2)
                    if views
                    else None
                ),
                "top_posts": top_posts,
            }
            cache.set(key, data, STATS_TIMEOUT)
        return DRFResponse(data=data, status=HTTP_200_OK)

    @action(methods=("GET",), detail=False, url_path="meta", url_name="meta")
    def meta(self, request: DRFRequest, *args: Any, **kwargs: Any) -> DRFResponse:
        """GET campaigns/meta: choices for filters (platforms, statuses, niches)."""
        from apps.campaigns.models import CampaignPlatform

        niches: list[dict[str, Any]] = [
            {"id": niche.id, "name": niche.get_translated("name"), "slug": niche.slug}
            for niche in Niche.objects.alive().order_by("name")
        ]
        return DRFResponse(
            data={
                "platforms": [
                    {"value": value, "label": label}
                    for value, label in CampaignPlatform.choices
                ],
                "statuses": [
                    {"value": value, "label": str(label)}
                    for value, label in CampaignStatus.choices
                ],
                "niches": niches,
                "ordering": [
                    "-created_at",
                    "created_at",
                    "-budget",
                    "budget",
                    "start_date",
                    "-start_date",
                    "end_date",
                    "-end_date",
                    "title",
                    "-title",
                ],
            },
            status=HTTP_200_OK,
        )

    @action(methods=("GET",), detail=False, url_path="dashboard", url_name="dashboard")
    def dashboard(self, request: DRFRequest, *args: Any, **kwargs: Any) -> DRFResponse:
        """GET campaigns/dashboard: numbers of the current user and of the market."""
        user: Any = request.user
        market_qs: QuerySet = Campaign.objects.alive().filter(
            status=CampaignStatus.ACTIVE
        )
        market: dict[str, Any] = {
            **market_qs.aggregate(
                active_campaigns=Count("id"),
                avg_budget=Avg("budget"),
                total_budget=Sum("budget", default=0),
            ),
            "by_platform": list(
                market_qs.values("platform")
                .annotate(count=Count("id"), budget=Sum("budget"))
                .order_by("-count")
            ),
            "by_niche": [
                {
                    "niche_id": row["niche_id"],
                    "niche": row["niche__name"],
                    "count": row["count"],
                    "budget": row["budget"],
                }
                for row in market_qs.values("niche_id", "niche__name")
                .annotate(count=Count("id"), budget=Sum("budget"))
                .order_by("-count")
            ],
        }

        if user.role == UserRole.BUSINESS:
            own: QuerySet = Campaign.objects.alive().filter(business=user)
            applications: QuerySet = Collaboration.objects.alive().filter(
                campaign__business=user
            )
            contracts: QuerySet = Contract.objects.alive().filter(
                collaboration__campaign__business=user
            )
            posts: QuerySet = Deliverable.objects.alive().filter(
                contract__collaboration__campaign__business=user
            )
            personal: dict[str, Any] = {
                "role": "business",
                **own.aggregate(
                    campaigns_total=Count("id"),
                    campaigns_active=Count(
                        "id", filter=Q(status=CampaignStatus.ACTIVE)
                    ),
                    budget_total=Sum("budget", default=0),
                ),
                **applications.aggregate(
                    applications_total=Count("id"),
                    applications_pending=Count(
                        "id", filter=Q(status=CollaborationStatus.SENT)
                    ),
                    applications_accepted=Count(
                        "id", filter=Q(status=CollaborationStatus.ACCEPTED)
                    ),
                ),
                **contracts.aggregate(
                    contracts_active=Count(
                        "id",
                        filter=Q(
                            status__in=(
                                ContractStatus.AGREED,
                                ContractStatus.IN_PROGRESS,
                            )
                        ),
                    ),
                    spent=Sum(
                        "total_amount",
                        filter=Q(
                            status__in=(
                                ContractStatus.IN_PROGRESS,
                                ContractStatus.COMPLETED,
                            )
                        ),
                        default=0,
                    ),
                ),
                **posts.aggregate(
                    views_total=Sum("views", default=0),
                    likes_total=Sum("likes", default=0),
                ),
                "campaigns_by_status": list(
                    own.values("status").annotate(count=Count("id")).order_by("status")
                ),
                "applications_by_status": list(
                    applications.values("status")
                    .annotate(count=Count("id"))
                    .order_by("status")
                ),
                "campaigns_by_platform": list(
                    own.values("platform")
                    .annotate(count=Count("id"), budget=Sum("budget"))
                    .order_by("-count")
                ),
            }
        else:
            applications = Collaboration.objects.alive().filter(blogger=user)
            contracts = Contract.objects.alive().filter(collaboration__blogger=user)
            posts = Deliverable.objects.alive().filter(
                contract__collaboration__blogger=user
            )
            counts: dict[str, Any] = applications.aggregate(
                applications_total=Count("id"),
                applications_pending=Count(
                    "id", filter=Q(status=CollaborationStatus.SENT)
                ),
                applications_accepted=Count(
                    "id", filter=Q(status=CollaborationStatus.ACCEPTED)
                ),
            )
            decided: int = applications.filter(
                status__in=(CollaborationStatus.ACCEPTED, CollaborationStatus.REJECTED)
            ).count()
            personal = {
                "role": "blogger",
                **counts,
                "acceptance_rate": (
                    round(counts["applications_accepted"] / decided * 100, 1)
                    if decided
                    else None
                ),
                **contracts.aggregate(
                    contracts_active=Count(
                        "id",
                        filter=Q(
                            status__in=(
                                ContractStatus.AGREED,
                                ContractStatus.IN_PROGRESS,
                            )
                        ),
                    ),
                    earned=Sum(
                        "total_amount",
                        filter=Q(status=ContractStatus.COMPLETED),
                        default=0,
                    ),
                    expected=Sum(
                        "total_amount",
                        filter=Q(
                            status__in=(
                                ContractStatus.AGREED,
                                ContractStatus.IN_PROGRESS,
                            )
                        ),
                        default=0,
                    ),
                ),
                **posts.aggregate(
                    posts_total=Count("id"),
                    views_total=Sum("views", default=0),
                    likes_total=Sum("likes", default=0),
                ),
                "avg_rating": Review.objects.alive()
                .filter(target=user)
                .aggregate(avg=Avg("rating"))["avg"],
                "applications_by_status": list(
                    applications.values("status")
                    .annotate(count=Count("id"))
                    .order_by("status")
                ),
                "applications_by_platform": list(
                    applications.values(platform=F("campaign__platform"))
                    .annotate(count=Count("id"))
                    .order_by("-count")
                ),
            }
        return DRFResponse(
            data={"personal": personal, "market": market}, status=HTTP_200_OK
        )


SAVED: QuerySet = SavedCampaign.objects.alive().select_related(
    "campaign",
    "campaign__niche",
    "campaign__business",
    "campaign__business__business_profile",
)


class SavedCampaignViewSet(DRFResponseMixin, ViewSet):
    """Saved campaigns (favorites) of the logged-in user: full CRUD on own rows."""

    permission_classes = (IsAuthenticated,)

    def own(self, request: DRFRequest) -> QuerySet:
        """Only the rows of the current user: nobody sees others' favorites."""
        return SAVED.filter(user=request.user, campaign__deleted_at__isnull=True)

    def list(self, request: DRFRequest, *args: Any, **kwargs: Any) -> DRFResponse:
        """GET saved: my saved campaigns, newest first."""
        return self.get_drf_response(
            request=request,
            data=self.own(request),
            serializer_class=SavedCampaignSerializer,
            many=True,
            paginator=FlexiblePagination(),
        )

    @action(methods=("GET",), detail=False, url_path="ids", url_name="ids")
    def ids(self, request: DRFRequest, *args: Any, **kwargs: Any) -> DRFResponse:
        """GET saved/ids: {campaign_id: saved_id} to paint the hearts in lists."""
        rows = self.own(request).values_list("campaign_id", "id")
        return DRFResponse(
            data={str(campaign_id): saved_id for campaign_id, saved_id in rows},
            status=HTTP_200_OK,
        )

    @validate_serializer_data(SavedCampaignCreateSerializer)
    def create(self, request: DRFRequest, *args: Any, **kwargs: Any) -> DRFResponse:
        """POST saved: {campaign, note}."""
        saved: SavedCampaign = kwargs["serializer"].save(user=request.user)
        clear_active_lists()
        return self.get_drf_response(
            request=request,
            data=SAVED.get(pk=saved.pk),
            serializer_class=SavedCampaignSerializer,
            status_code=HTTP_201_CREATED,
        )

    def _find_own(self, request: DRFRequest, pk: str) -> SavedCampaign | None:
        if not str(pk).isdigit():
            return None
        return self.own(request).filter(pk=pk).first()

    def _not_found(self) -> DRFResponse:
        return DRFResponse(
            data={"detail": _("Saved campaign was not found.")}, status=404
        )

    def retrieve(
        self, request: DRFRequest, pk: str, *args: Any, **kwargs: Any
    ) -> DRFResponse:
        """GET saved/<pk>."""
        saved: SavedCampaign | None = self._find_own(request, pk)
        if saved is None:
            return self._not_found()
        return self.get_drf_response(
            request=request, data=saved, serializer_class=SavedCampaignSerializer
        )

    def update(
        self, request: DRFRequest, pk: str, *args: Any, **kwargs: Any
    ) -> DRFResponse:
        """PUT/PATCH saved/<pk>: change the note."""
        saved: SavedCampaign | None = self._find_own(request, pk)
        if saved is None:
            return self._not_found()
        serializer = SavedCampaignUpdateSerializer(
            instance=saved,
            data=request.data,
            partial=request.method == "PATCH",
            context={"request": request},
        )
        if not serializer.is_valid():
            return DRFResponse(data=serializer.errors, status=HTTP_400_BAD_REQUEST)
        serializer.save()
        return self.get_drf_response(
            request=request,
            data=SAVED.get(pk=saved.pk),
            serializer_class=SavedCampaignSerializer,
        )

    partial_update = update

    def destroy(
        self, request: DRFRequest, pk: str, *args: Any, **kwargs: Any
    ) -> DRFResponse:
        """DELETE saved/<pk>: remove from favorites."""
        saved: SavedCampaign | None = self._find_own(request, pk)
        if saved is None:
            return self._not_found()
        saved.delete()
        clear_active_lists()
        return DRFResponse(status=HTTP_204_NO_CONTENT)
