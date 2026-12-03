"""Serializers of the campaigns app: one serializer for one job.

Data model of a campaign (what the API returns in the detail view):
    id, title, description, platform, platform_display, status, status_display,
    budget (KZT), start_date, end_date, days_left, is_running,
    niche {id, name, slug}, business {id, full_name, company_name, city, website},
    applications_count, saved_count, my_application {id, status} | null,
    is_saved, is_owner, created_at, updated_at
"""

from datetime import date
from decimal import Decimal
from typing import Any

from django.utils import timezone
from django.utils.translation import gettext_lazy as _
from rest_framework.serializers import (
    BooleanField,
    CharField,
    ChoiceField,
    DateField,
    DecimalField,
    IntegerField,
    ModelSerializer,
    PrimaryKeyRelatedField,
    Serializer,
    SerializerMethodField,
    ValidationError,
)

from apps.campaigns.models import (
    Campaign,
    CampaignPlatform,
    CampaignStatus,
    SavedCampaign,
)
from apps.users.models import Niche

ORDERING_FIELDS = ("budget", "start_date", "end_date", "created_at", "title")
ORDERING_CHOICES = tuple(ORDERING_FIELDS) + tuple(f"-{f}" for f in ORDERING_FIELDS)
SEARCH_MAX_LENGTH = 100


class NicheShortSerializer(ModelSerializer):
    """Niche inside a campaign: the name in the language of the request."""

    name = SerializerMethodField()

    class Meta:
        """Meta class for NicheShortSerializer."""

        model = Niche
        fields = ("id", "name", "slug")

    def get_name(self, niche: Niche) -> str:
        """Name of the niche in the active language."""
        return niche.get_translated("name")


class CampaignListSerializer(ModelSerializer):
    """Short campaign for cards in lists."""

    niche = NicheShortSerializer(read_only=True)
    platform_display = CharField(source="get_platform_display", read_only=True)
    status_display = CharField(source="get_status_display", read_only=True)
    company_name = SerializerMethodField()
    applications_count = IntegerField(read_only=True, default=0)
    days_left = IntegerField(read_only=True)

    class Meta:
        """Meta class for CampaignListSerializer."""

        model = Campaign
        fields = (
            "id",
            "title",
            "description",
            "platform",
            "platform_display",
            "status",
            "status_display",
            "budget",
            "start_date",
            "end_date",
            "days_left",
            "niche",
            "company_name",
            "applications_count",
            "created_at",
        )

    def get_company_name(self, campaign: Campaign) -> str:
        """Company name from the business profile, or the name of the user."""
        profile: Any = getattr(campaign.business, "business_profile", None)
        if profile is not None and profile.deleted_at is None:
            return profile.company_name
        return campaign.business.full_name


class CampaignDetailSerializer(CampaignListSerializer):
    """Full campaign with the business card and the state of the current user."""

    business = SerializerMethodField()
    is_running = BooleanField(read_only=True)
    saved_count = IntegerField(read_only=True, default=0)
    my_application = SerializerMethodField()
    is_saved = SerializerMethodField()
    is_owner = SerializerMethodField()

    class Meta(CampaignListSerializer.Meta):
        """Meta class for CampaignDetailSerializer."""

        fields = CampaignListSerializer.Meta.fields + (
            "business",
            "is_running",
            "saved_count",
            "my_application",
            "is_saved",
            "is_owner",
            "updated_at",
        )

    def _user(self) -> Any:
        request: Any = self.context.get("request")
        user: Any = getattr(request, "user", None)
        return user if user is not None and user.is_authenticated else None

    def get_business(self, campaign: Campaign) -> dict[str, Any]:
        """Public card of the business that runs the campaign."""
        profile: Any = getattr(campaign.business, "business_profile", None)
        has_profile: bool = profile is not None and profile.deleted_at is None
        return {
            "id": campaign.business_id,
            "full_name": campaign.business.full_name,
            "company_name": profile.company_name if has_profile else "",
            "city": profile.city if has_profile else "",
            "website": profile.website if has_profile else "",
            "description": profile.description if has_profile else "",
        }

    def get_my_application(self, campaign: Campaign) -> dict[str, Any] | None:
        """The application of the current blogger to this campaign, if any."""
        user: Any = self._user()
        if user is None:
            return None
        collaboration: Any = (
            campaign.collaborations.filter(blogger=user, deleted_at__isnull=True)
            .values("id", "status", "offered_price")
            .first()
        )
        return collaboration

    def get_is_saved(self, campaign: Campaign) -> bool:
        """The current user saved this campaign."""
        user: Any = self._user()
        if user is None:
            return False
        return (
            SavedCampaign.objects.alive().filter(user=user, campaign=campaign).exists()
        )

    def get_is_owner(self, campaign: Campaign) -> bool:
        """The current user is the business that owns the campaign."""
        user: Any = self._user()
        return bool(user and campaign.business_id == user.id)


class CampaignWriteSerializer(ModelSerializer):
    """Shared checks of create and update."""

    niche = PrimaryKeyRelatedField(queryset=Niche.objects.alive())

    class Meta:
        """Meta class for CampaignWriteSerializer."""

        model = Campaign
        fields = (
            "title",
            "description",
            "platform",
            "niche",
            "budget",
            "start_date",
            "end_date",
        )

    def validate_title(self, value: str) -> str:
        """No spaces around, at least 3 letters."""
        value = value.strip()
        if len(value) < 3:
            raise ValidationError(_("The title must have at least 3 characters."))
        return value

    def validate_budget(self, value: Decimal) -> Decimal:
        """The budget must be positive."""
        if value <= 0:
            raise ValidationError(_("The budget must be bigger than zero."))
        return value

    def validate(self, attrs: dict[str, Any]) -> dict[str, Any]:
        """Dates in the right order and a title that the business does not use."""
        instance: Campaign | None = self.instance
        start: date | None = attrs.get(
            "start_date", getattr(instance, "start_date", None)
        )
        end: date | None = attrs.get("end_date", getattr(instance, "end_date", None))
        if start and end and end < start:
            raise ValidationError(
                {"end_date": [_("The end date must not be before the start date.")]}
            )

        title: str | None = attrs.get("title")
        if title:
            user: Any = self.context["request"].user
            business_id: int = instance.business_id if instance else user.id
            same_title = Campaign.objects.alive().filter(
                business_id=business_id, title__iexact=title
            )
            if instance is not None:
                same_title = same_title.exclude(pk=instance.pk)
            if same_title.exists():
                raise ValidationError(
                    {"title": [_("You already have a campaign with this title.")]}
                )
        return attrs


class CampaignCreateSerializer(CampaignWriteSerializer):
    """A business creates a campaign. It starts as a draft."""

    def validate_end_date(self, value: date) -> date:
        """A new campaign cannot end in the past."""
        if value < timezone.now().date():
            raise ValidationError(_("The end date cannot be in the past."))
        return value


class CampaignUpdateSerializer(CampaignWriteSerializer):
    """The owner changes a campaign that is not closed."""


class CampaignFilterSerializer(Serializer):
    """Query params of the list.

    ?search=coffee&niche=2&platform=instagram&status=active&budget_min=100000
    &budget_max=900000&start_from=2026-01-01&end_to=2026-12-31
    &ordering=-budget&page=1&page_size=12
    """

    search = CharField(required=False, allow_blank=True, max_length=SEARCH_MAX_LENGTH)
    niche = IntegerField(required=False, min_value=1)
    platform = ChoiceField(choices=CampaignPlatform.choices, required=False)
    status = ChoiceField(choices=CampaignStatus.choices, required=False)
    budget_min = DecimalField(required=False, max_digits=12, decimal_places=2)
    budget_max = DecimalField(required=False, max_digits=12, decimal_places=2)
    start_from = DateField(required=False)
    end_to = DateField(required=False)
    city = CharField(required=False, allow_blank=True, max_length=100)
    ordering = ChoiceField(choices=ORDERING_CHOICES, required=False)

    def validate(self, attrs: dict[str, Any]) -> dict[str, Any]:
        """budget_min cannot be bigger than budget_max."""
        low: Any = attrs.get("budget_min")
        high: Any = attrs.get("budget_max")
        if low is not None and high is not None and low > high:
            raise ValidationError(
                {"budget_min": [_("budget_min must not be bigger than budget_max.")]}
            )
        return attrs


class EmptySerializer(Serializer):
    """For actions without a body."""


class SavedCampaignSerializer(ModelSerializer):
    """A saved campaign with the campaign card inside."""

    campaign_data = CampaignListSerializer(source="campaign", read_only=True)

    class Meta:
        """Meta class for SavedCampaignSerializer."""

        model = SavedCampaign
        fields = ("id", "campaign", "campaign_data", "note", "created_at", "updated_at")
        read_only_fields = ("id", "created_at", "updated_at")


class SavedCampaignCreateSerializer(ModelSerializer):
    """Save a campaign: {campaign: 3, note: "call them on Monday"}."""

    campaign = PrimaryKeyRelatedField(queryset=Campaign.objects.alive())

    class Meta:
        """Meta class for SavedCampaignCreateSerializer."""

        model = SavedCampaign
        fields = ("campaign", "note")

    def validate(self, attrs: dict[str, Any]) -> dict[str, Any]:
        """One campaign can be saved only once by one user."""
        user: Any = self.context["request"].user
        if (
            SavedCampaign.objects.alive()
            .filter(user=user, campaign=attrs["campaign"])
            .exists()
        ):
            raise ValidationError({"campaign": [_("You already saved this campaign.")]})
        return attrs


class SavedCampaignUpdateSerializer(ModelSerializer):
    """Change only the note of a saved campaign."""

    class Meta:
        """Meta class for SavedCampaignUpdateSerializer."""

        model = SavedCampaign
        fields = ("note",)
