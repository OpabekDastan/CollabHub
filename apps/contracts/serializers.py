"""Serializers of the contracts app.

Data model of a contract (detail view):
    id, collaboration, status, status_display, total_amount (KZT), deadline,
    cancel_reason, campaign {id, title, platform}, blogger {id, full_name, nickname},
    business {id, full_name, company_name}, items [{id, content_type, quantity,
    price, subtotal}], posts_submitted, posts_approved, my_side (business|blogger),
    my_review_id, created_at, updated_at
"""

from decimal import Decimal
from typing import Any

from django.utils import timezone
from django.utils.translation import gettext_lazy as _
from rest_framework.serializers import (
    CharField,
    ChoiceField,
    DecimalField,
    ModelSerializer,
    PrimaryKeyRelatedField,
    Serializer,
    SerializerMethodField,
    ValidationError,
)

from apps.collaborations.models import Collaboration, CollaborationStatus
from apps.contracts.models import Contract, ContractItem, ContractStatus

REASON_MAX_LENGTH = 500
ORDERING_CHOICES = (
    "created_at",
    "-created_at",
    "deadline",
    "-deadline",
    "total_amount",
    "-total_amount",
)


class ContractItemSerializer(ModelSerializer):
    """One line of the contract: what and how many."""

    subtotal = DecimalField(max_digits=12, decimal_places=2, read_only=True)
    content_type_display = CharField(source="get_content_type_display", read_only=True)

    class Meta:
        """Meta class for ContractItemSerializer."""

        model = ContractItem
        fields = (
            "id",
            "contract",
            "content_type",
            "content_type_display",
            "quantity",
            "price",
            "subtotal",
        )
        read_only_fields = ("id",)

    def validate_contract(self, contract: Contract) -> Contract:
        """Items are added only to a draft contract of the current business."""
        user: Any = self.context["request"].user
        if contract.deleted_at is not None:
            raise ValidationError(_("This contract was deleted."))
        if contract.collaboration.campaign.business_id != user.id:
            raise ValidationError(_("Only the business of this contract can do this."))
        if contract.status != ContractStatus.DRAFT:
            raise ValidationError(_("Only a draft contract can be changed."))
        return contract

    def validate(self, attrs: dict[str, Any]) -> dict[str, Any]:
        """One line per content type in a contract."""
        contract: Contract | None = attrs.get("contract") or getattr(
            self.instance, "contract", None
        )
        content_type: str | None = attrs.get("content_type") or getattr(
            self.instance, "content_type", None
        )
        same = ContractItem.objects.alive().filter(
            contract=contract, content_type=content_type
        )
        if self.instance is not None:
            same = same.exclude(pk=self.instance.pk)
        if same.exists():
            raise ValidationError(
                {"content_type": [_("This content type is already in the contract.")]}
            )
        return attrs


class ContractItemUpdateSerializer(ContractItemSerializer):
    """The contract of an item does not change."""

    class Meta(ContractItemSerializer.Meta):
        """Meta class for ContractItemUpdateSerializer."""

        read_only_fields = ("id", "contract")


class ContractListSerializer(ModelSerializer):
    """Contract card for lists."""

    status_display = CharField(source="get_status_display", read_only=True)
    campaign = SerializerMethodField()
    blogger = SerializerMethodField()
    business = SerializerMethodField()
    my_side = SerializerMethodField()

    class Meta:
        """Meta class for ContractListSerializer."""

        model = Contract
        fields = (
            "id",
            "collaboration",
            "status",
            "status_display",
            "total_amount",
            "deadline",
            "campaign",
            "blogger",
            "business",
            "my_side",
            "created_at",
        )

    def get_campaign(self, contract: Contract) -> dict[str, Any]:
        """The campaign of the contract."""
        campaign: Any = contract.collaboration.campaign
        return {
            "id": campaign.id,
            "title": campaign.title,
            "platform": campaign.platform,
        }

    def get_blogger(self, contract: Contract) -> dict[str, Any]:
        """The blogger side."""
        blogger: Any = contract.collaboration.blogger
        profile: Any = getattr(blogger, "blogger_profile", None)
        return {
            "id": blogger.id,
            "full_name": blogger.full_name,
            "nickname": profile.nickname if profile is not None else "",
        }

    def get_business(self, contract: Contract) -> dict[str, Any]:
        """The business side."""
        business: Any = contract.collaboration.campaign.business
        profile: Any = getattr(business, "business_profile", None)
        return {
            "id": business.id,
            "full_name": business.full_name,
            "company_name": profile.company_name if profile is not None else "",
        }

    def get_my_side(self, contract: Contract) -> str | None:
        """Which side the current user is."""
        user: Any = self.context["request"].user
        if contract.collaboration.blogger_id == user.id:
            return "blogger"
        if contract.collaboration.campaign.business_id == user.id:
            return "business"
        return None


class ContractDetailSerializer(ContractListSerializer):
    """Full contract with items, post counters and the user's review."""

    items = SerializerMethodField()
    posts_submitted = SerializerMethodField()
    posts_approved = SerializerMethodField()
    my_review_id = SerializerMethodField()

    class Meta(ContractListSerializer.Meta):
        """Meta class for ContractDetailSerializer."""

        fields = ContractListSerializer.Meta.fields + (
            "cancel_reason",
            "items",
            "posts_submitted",
            "posts_approved",
            "my_review_id",
            "updated_at",
        )

    def get_items(self, contract: Contract) -> list[dict[str, Any]]:
        """Live items of the contract."""
        items = ContractItem.objects.alive().filter(contract=contract)
        return ContractItemSerializer(items, many=True).data

    def get_posts_submitted(self, contract: Contract) -> int:
        """All live posts of the contract."""
        return contract.deliverables.filter(deleted_at__isnull=True).count()

    def get_posts_approved(self, contract: Contract) -> int:
        """Approved posts of the contract."""
        return contract.deliverables.filter(
            deleted_at__isnull=True, status="approved"
        ).count()

    def get_my_review_id(self, contract: Contract) -> int | None:
        """The review the current user left for this contract."""
        user: Any = self.context["request"].user
        return (
            contract.reviews.filter(author=user, deleted_at__isnull=True)
            .values_list("id", flat=True)
            .first()
        )


class ContractCreateSerializer(ModelSerializer):
    """The business makes a contract from an accepted application."""

    collaboration = PrimaryKeyRelatedField(queryset=Collaboration.objects.alive())

    class Meta:
        """Meta class for ContractCreateSerializer."""

        model = Contract
        fields = ("collaboration", "total_amount", "deadline")

    def validate_collaboration(self, collaboration: Collaboration) -> Collaboration:
        """Own, accepted and without a live contract (checked before the DB)."""
        user: Any = self.context["request"].user
        if collaboration.campaign.business_id != user.id:
            raise ValidationError(_("This application is not to your campaign."))
        if collaboration.status != CollaborationStatus.ACCEPTED:
            raise ValidationError(_("A contract needs an accepted application."))
        has_live: bool = (
            Contract.objects.alive()
            .filter(collaboration=collaboration)
            .exclude(status=ContractStatus.CANCELLED)
            .exists()
        )
        if has_live:
            raise ValidationError(_("This application already has a contract."))
        return collaboration

    def validate_total_amount(self, value: Decimal) -> Decimal:
        """The sum cannot be negative."""
        if value < 0:
            raise ValidationError(_("The amount cannot be negative."))
        return value

    def validate_deadline(self, value: Any) -> Any:
        """The deadline cannot be in the past."""
        if value < timezone.now().date():
            raise ValidationError(_("The deadline cannot be in the past."))
        return value


class ContractUpdateSerializer(ModelSerializer):
    """The business changes a draft: only the deadline (sum comes from items)."""

    class Meta:
        """Meta class for ContractUpdateSerializer."""

        model = Contract
        fields = ("deadline",)

    def validate_deadline(self, value: Any) -> Any:
        """The deadline cannot be in the past."""
        if value < timezone.now().date():
            raise ValidationError(_("The deadline cannot be in the past."))
        return value


class ContractCancelSerializer(Serializer):
    """Cancel needs a reason."""

    reason = CharField(max_length=REASON_MAX_LENGTH)


class ContractFilterSerializer(Serializer):
    """?status=in_progress&ordering=deadline&search=coffee"""

    status = ChoiceField(choices=ContractStatus.choices, required=False)
    ordering = ChoiceField(choices=ORDERING_CHOICES, required=False)
    search = CharField(required=False, allow_blank=True, max_length=100)


class EmptySerializer(Serializer):
    """For actions without a body."""
