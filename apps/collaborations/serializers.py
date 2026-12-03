"""Serializers of the collaborations app: one serializer for one job."""

from decimal import Decimal
from typing import Any

from django.utils.translation import gettext_lazy as _
from rest_framework.serializers import (
    CharField,
    ChoiceField,
    DecimalField,
    IntegerField,
    ModelSerializer,
    PrimaryKeyRelatedField,
    Serializer,
    SerializerMethodField,
    ValidationError,
)

from apps.campaigns.models import Campaign, CampaignStatus
from apps.collaborations.models import (
    Collaboration,
    CollaborationStatus,
    CollaborationStatusHistory,
)

COMMENT_MAX_LENGTH = 500


class CollaborationListSerializer(ModelSerializer):
    """Short view of a collaboration for lists."""

    campaign_title = CharField(source="campaign.title", read_only=True)
    campaign_platform = CharField(source="campaign.platform", read_only=True)
    campaign_budget = DecimalField(
        source="campaign.budget", max_digits=12, decimal_places=2, read_only=True
    )
    campaign_status = CharField(source="campaign.status", read_only=True)
    blogger_name = CharField(source="blogger.full_name", read_only=True)
    blogger_nickname = SerializerMethodField()
    company_name = SerializerMethodField()
    status_display = CharField(source="get_status_display", read_only=True)
    contract_id = SerializerMethodField()

    class Meta:
        """Meta class for CollaborationListSerializer."""

        model = Collaboration
        fields = (
            "id",
            "campaign",
            "campaign_title",
            "campaign_platform",
            "campaign_budget",
            "campaign_status",
            "company_name",
            "blogger",
            "blogger_name",
            "blogger_nickname",
            "offered_price",
            "message",
            "status",
            "status_display",
            "contract_id",
            "created_at",
            "updated_at",
        )

    def get_blogger_nickname(self, collaboration: Collaboration) -> str:
        """Public nickname of the blogger, if the profile exists."""
        profile: Any = getattr(collaboration.blogger, "blogger_profile", None)
        return profile.nickname if profile is not None else ""

    def get_company_name(self, collaboration: Collaboration) -> str:
        """Company of the campaign owner."""
        business: Any = collaboration.campaign.business
        profile: Any = getattr(business, "business_profile", None)
        return profile.company_name if profile is not None else business.full_name

    def get_contract_id(self, collaboration: Collaboration) -> int | None:
        """The live contract made from this application, if there is one."""
        return (
            collaboration.contracts.filter(deleted_at__isnull=True)
            .exclude(status="cancelled")
            .values_list("id", flat=True)
            .first()
        )


class CollaborationDetailSerializer(CollaborationListSerializer):
    """Full view of one collaboration."""

    class Meta(CollaborationListSerializer.Meta):
        """Meta class for CollaborationDetailSerializer."""

        fields = CollaborationListSerializer.Meta.fields


class CollaborationCreateSerializer(ModelSerializer):
    """A blogger applies to a campaign. The blogger comes from the token."""

    campaign = PrimaryKeyRelatedField(queryset=Campaign.objects.alive())

    class Meta:
        """Meta class for CollaborationCreateSerializer."""

        model = Collaboration
        fields = ("campaign", "message", "offered_price")

    def validate_campaign(self, campaign: Campaign) -> Campaign:
        """Only an active campaign takes applications."""
        if campaign.status != CampaignStatus.ACTIVE:
            raise ValidationError(_("You can apply only to an active campaign."))
        return campaign

    def validate_offered_price(self, price: Decimal) -> Decimal:
        """The price cannot be below zero."""
        if price < 0:
            raise ValidationError(_("The price cannot be negative."))
        return price

    def validate(self, attrs: dict[str, Any]) -> dict[str, Any]:
        """One blogger can apply to one campaign only once."""
        blogger: Any = self.context["request"].user
        already_applied: bool = (
            Collaboration.objects.alive()
            .filter(campaign=attrs["campaign"], blogger=blogger)
            .exists()
        )
        if already_applied:
            raise ValidationError(_("You have already applied to this campaign."))
        return attrs


class CollaborationUpdateSerializer(ModelSerializer):
    """The blogger changes the message or the price while status is 'sent'."""

    class Meta:
        """Meta class for CollaborationUpdateSerializer."""

        model = Collaboration
        fields = ("message", "offered_price")

    def validate_offered_price(self, price: Decimal) -> Decimal:
        """The price cannot be below zero."""
        if price < 0:
            raise ValidationError(_("The price cannot be negative."))
        return price


class CollaborationDecisionSerializer(Serializer):
    """Accept or withdraw: the comment is optional."""

    comment = CharField(
        required=False,
        allow_blank=True,
        max_length=COMMENT_MAX_LENGTH,
    )


class CollaborationRejectSerializer(Serializer):
    """Reject: the business must explain why."""

    comment = CharField(max_length=COMMENT_MAX_LENGTH)


ORDERING_CHOICES = (
    "created_at",
    "-created_at",
    "offered_price",
    "-offered_price",
    "status",
    "-status",
)


class CollaborationFilterSerializer(Serializer):
    """Query params of the lists: ?status=sent&campaign=3&search=&ordering=."""

    status = ChoiceField(choices=CollaborationStatus.choices, required=False)
    campaign = IntegerField(required=False, min_value=1)
    search = CharField(required=False, allow_blank=True, max_length=100)
    ordering = ChoiceField(choices=ORDERING_CHOICES, required=False)


class StatusHistorySerializer(ModelSerializer):
    """One row of the status history."""

    class Meta:
        """Meta class for StatusHistorySerializer."""

        model = CollaborationStatusHistory
        fields = (
            "id",
            "collaboration",
            "old_status",
            "new_status",
            "comment",
            "created_at",
        )
        read_only_fields = ("id", "created_at")
