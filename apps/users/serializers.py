"""Serializers of the users app."""

# Python modules
from typing import Any

# Django modules
from django.contrib.auth.password_validation import validate_password
from django.core.cache import cache
from django.core.exceptions import ValidationError as DjangoValidationError
from django.utils.translation import gettext_lazy as _

# Django REST Framework
from rest_framework.serializers import (
    CharField,
    ChoiceField,
    EmailField,
    ModelSerializer,
    Serializer,
    ValidationError,
)
from rest_framework_simplejwt.exceptions import TokenError
from rest_framework_simplejwt.serializers import TokenRefreshSerializer
from rest_framework_simplejwt.tokens import RefreshToken

# Project modules
from apps.users.models import CustomUser, Language
from apps.users.otp import OTP_LENGTH, RESET, VERIFY, check_otp

PASSWORD_MAX_LEN = 128
JWT_BLACKLIST_KEY = "jwt:blacklist:{jti}"


# ---------- Auth ----------


class RegisterSerializer(ModelSerializer):
    """Data for registration. The password goes in, but never out."""

    password = CharField(write_only=True, max_length=PASSWORD_MAX_LEN)

    class Meta:
        """Meta class for RegisterSerializer."""

        model = CustomUser
        fields = (
            "email",
            "full_name",
            "role",
            "password",
            "preferred_language",
        )

    def validate_email(self, value: str) -> str:
        """Save emails in lower case, so login always finds the user."""
        email: str = value.lower()
        if CustomUser.objects.filter(email=email).exists():
            raise ValidationError(_("A user with this email already exists."))
        return email

    def validate(self, attrs: dict[str, Any]) -> dict[str, Any]:
        """Check the password with the validators from AUTH_PASSWORD_VALIDATORS."""
        user: CustomUser = CustomUser(
            email=attrs["email"],
            full_name=attrs["full_name"],
        )
        try:
            validate_password(attrs["password"], user=user)
        except DjangoValidationError as error:
            raise ValidationError({"password": list(error.messages)}) from error
        return attrs

    def create(self, validated_data: dict[str, Any]) -> CustomUser:
        """Create the user with a hashed password. Not active before the code."""
        return CustomUser.objects.create_user(is_active=False, **validated_data)


class VerifyEmailSerializer(Serializer):
    """Email and the 6-digit code from the email."""

    email = EmailField()
    code = CharField(min_length=OTP_LENGTH, max_length=OTP_LENGTH)

    def validate_email(self, value: str) -> str:
        """Emails are saved in lower case."""
        return value.lower()

    def validate(self, attrs: dict[str, Any]) -> dict[str, Any]:
        """Find a not verified user and check the code."""
        user: CustomUser | None = (
            CustomUser.objects.alive()
            .filter(email=attrs["email"], is_email_verified=False)
            .first()
        )
        if user is None or not check_otp(VERIFY, attrs["email"], attrs["code"]):
            raise ValidationError({"code": [_("The code is wrong or expired.")]})
        attrs["user"] = user
        return attrs


class EmailSerializer(Serializer):
    """Only an email: for resend-code and password-reset."""

    email = EmailField()

    def validate_email(self, value: str) -> str:
        """Emails are saved in lower case."""
        return value.lower()


class LoginSerializer(Serializer):
    """Email and password. One error for both, so emails are not exposed."""

    email = EmailField()
    password = CharField(write_only=True, max_length=PASSWORD_MAX_LEN)

    def validate_email(self, value: str) -> str:
        """Emails are saved in lower case."""
        return value.lower()

    def validate(self, attrs: dict[str, Any]) -> dict[str, Any]:
        """Find an active, not deleted user and check the password."""
        user: CustomUser | None = (
            CustomUser.objects.alive()
            .filter(email=attrs["email"], is_active=True)
            .first()
        )
        if user is None or not user.check_password(attrs["password"]):
            raise ValidationError(_("Invalid email or password."))
        attrs["user"] = user
        return attrs


class LogoutSerializer(Serializer):
    """The refresh token that goes to the blacklist."""

    refresh = CharField()

    def validate_refresh(self, value: str) -> RefreshToken:
        """Turn the string into a token. A bad or old token is an error."""
        try:
            return RefreshToken(value)
        except TokenError as error:
            raise ValidationError(_("The token is invalid or expired.")) from error

    def validate(self, attrs: dict[str, Any]) -> dict[str, Any]:
        """Only the owner of the token can log it out."""
        token: RefreshToken = attrs["refresh"]
        user: CustomUser = self.context["request"].user
        if str(token["user_id"]) != str(user.id):
            raise ValidationError({"refresh": [_("This token is not yours.")]})
        return attrs


class BlacklistTokenRefreshSerializer(TokenRefreshSerializer):
    """The usual refresh, but a token from the blacklist doesn't work."""

    def validate(self, attrs: dict[str, Any]) -> dict[str, Any]:
        """Check the blacklist in Redis, then make a new access token."""
        token: RefreshToken = RefreshToken(attrs["refresh"])
        if cache.get(JWT_BLACKLIST_KEY.format(jti=token["jti"])) is not None:
            raise TokenError(_("Token is blacklisted"))
        return super().validate(attrs)


class PasswordResetConfirmSerializer(Serializer):
    """Email, the code from the email and a new password."""

    email = EmailField()
    code = CharField(min_length=OTP_LENGTH, max_length=OTP_LENGTH)
    new_password = CharField(write_only=True, max_length=PASSWORD_MAX_LEN)

    def validate_email(self, value: str) -> str:
        """Emails are saved in lower case."""
        return value.lower()

    def validate(self, attrs: dict[str, Any]) -> dict[str, Any]:
        """Check the new password first: a right code is deleted after use."""
        user: CustomUser | None = (
            CustomUser.objects.alive()
            .filter(email=attrs["email"], is_active=True)
            .first()
        )
        if user is None:
            raise ValidationError({"code": [_("The code is wrong or expired.")]})
        try:
            validate_password(attrs["new_password"], user=user)
        except DjangoValidationError as error:
            raise ValidationError({"new_password": list(error.messages)}) from error
        if not check_otp(RESET, attrs["email"], attrs["code"]):  # ✅ ФИКС №8
            raise ValidationError({"code": [_("The code is wrong or expired.")]})
        attrs["user"] = user
        return attrs


# ---------- The own account ----------


class CustomUserBaseSerializer(ModelSerializer):
    """Base serializer for CustomUser. Never send it to the client."""

    class Meta:
        """Meta class for CustomUserBaseSerializer."""

        model = CustomUser
        fields = "__all__"


class CustomUserMeSerializer(CustomUserBaseSerializer):
    """The own account: what the user sees about themselves."""

    class Meta(CustomUserBaseSerializer.Meta):
        """Meta class for CustomUserMeSerializer."""

        fields = (
            "id",
            "email",
            "full_name",
            "role",
            "preferred_language",
            "is_email_verified",
            "created_at",
        )


class CustomUserUpdateSerializer(CustomUserBaseSerializer):
    """What can be changed in an account: only the name."""

    class Meta(CustomUserBaseSerializer.Meta):
        """Meta class for CustomUserUpdateSerializer."""

        fields = ("full_name",)


class LanguageSerializer(Serializer):
    """The new language of the user: en, ru or kk"""

    preferred_language = ChoiceField(choices=Language.choices)

    def validate(self, attrs: dict[str, Any]) -> dict[str, Any]:
        """PATCH makes every field optional, but here the field is required."""
        if "preferred_language" not in attrs:
            raise ValidationError(
                {"preferred_language": [_("This field is required.")]}
            )
        return attrs
