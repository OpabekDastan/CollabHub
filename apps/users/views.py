"""Views of the users app."""

# Python modules
import time
from typing import Any

# Django modules
from django.core.cache import cache
from django.utils import translation
from django.utils.translation import gettext_lazy as _

# Django REST Framework
from rest_framework.decorators import action
from rest_framework.permissions import AllowAny, IsAuthenticated
from rest_framework.request import Request as DRFRequest
from rest_framework.response import Response as DRFResponse
from rest_framework.status import HTTP_200_OK, HTTP_201_CREATED
from rest_framework.viewsets import ViewSet
from rest_framework_simplejwt.tokens import RefreshToken
from rest_framework_simplejwt.views import TokenRefreshView

# Project modules
from apps.abstracts.decorators import validate_serializer_data
from apps.abstracts.middleware import USER_LANGUAGE_KEY, USER_LANGUAGE_TIMEOUT
from apps.abstracts.mixins import DRFResponseMixin
from apps.abstracts.ratelimit import rate_limit
from apps.users.models import CustomUser
from apps.users.otp import RESET, VERIFY, create_otp
from apps.users.serializers import (
    JWT_BLACKLIST_KEY,
    BlacklistTokenRefreshSerializer,
    CustomUserMeSerializer,
    CustomUserUpdateSerializer,
    EmailSerializer,
    LanguageSerializer,
    LoginSerializer,
    LogoutSerializer,
    PasswordResetConfirmSerializer,
    RegisterSerializer,
    VerifyEmailSerializer,
)
from apps.users.tasks import send_password_reset_code, send_verification_code


class BlacklistTokenRefreshView(TokenRefreshView):
    """POST /api/token/refresh/: a new access token, if refresh is not blacklisted."""

    serializer_class = BlacklistTokenRefreshSerializer


class AuthViewSet(DRFResponseMixin, ViewSet):
    """Registration, login, logout, password reset and the own account."""

    permission_classes = (AllowAny,)

    def get_tokens(self, user: CustomUser) -> dict[str, Any]:
        """Make access and refresh tokens for the user."""
        refresh_token: RefreshToken = RefreshToken.for_user(user)
        return {
            "id": user.id,
            "email": user.email,
            "full_name": user.full_name,
            "role": user.role,
            "preferred_language": user.preferred_language,
            "access": str(refresh_token.access_token),
            "refresh": str(refresh_token),
        }

    @action(
        methods=("POST",),
        detail=False,
        url_path="register",
        url_name="register",
    )
    @rate_limit(scope="ip", limit=3, period="minute")
    @validate_serializer_data(serializer_class=RegisterSerializer)
    def register(self, request: DRFRequest, *args: Any, **kwargs: Any) -> DRFResponse:
        """Create a not active user and send a code to the email."""
        serializer: RegisterSerializer = kwargs["serializer"]
        user: CustomUser = serializer.save()
        create_otp(VERIFY, user.email)
        send_verification_code.delay(user_id=user.id)
        return self.get_drf_response(
            request=request,
            data=user,
            serializer_class=CustomUserMeSerializer,
            status_code=HTTP_201_CREATED,
        )

    @action(
        methods=("POST",),
        detail=False,
        url_path="verify-email",
        url_name="verify-email",
    )
    @rate_limit(scope="ip", limit=5, period="minute")
    @validate_serializer_data(serializer_class=VerifyEmailSerializer)
    def verify_email(
        self, request: DRFRequest, *args: Any, **kwargs: Any
    ) -> DRFResponse:
        """The code is right: turn the user on and give tokens at once."""
        user: CustomUser = kwargs["validated_data"]["user"]
        user.is_active = True
        user.is_email_verified = True
        user.save(update_fields=["is_active", "is_email_verified", "updated_at"])
        return DRFResponse(data=self.get_tokens(user), status=HTTP_200_OK)

    @action(
        methods=("POST",),
        detail=False,
        url_path="resend-code",
        url_name="resend-code",
    )
    @rate_limit(scope="user_or_ip", limit=1, period="minute")
    @validate_serializer_data(serializer_class=EmailSerializer)
    def resend_code(
        self, request: DRFRequest, *args: Any, **kwargs: Any
    ) -> DRFResponse:
        """Make a new code instead of the old one and send it."""
        email: str = kwargs["validated_data"]["email"]
        user: CustomUser | None = (
            CustomUser.objects.alive()
            .filter(email=email, is_email_verified=False)
            .first()
        )
        if user is not None:
            create_otp(VERIFY, user.email)
            send_verification_code.delay(user_id=user.id)
        return DRFResponse(
            data={"detail": _("If this email waits for a code, we sent a new one.")},
            status=HTTP_200_OK,
        )

    @action(
        methods=("POST",),
        detail=False,
        url_path="login",
        url_name="login",
    )
    @rate_limit(scope="ip", limit=5, period="minute")
    @validate_serializer_data(serializer_class=LoginSerializer)
    def login(self, request: DRFRequest, *args: Any, **kwargs: Any) -> DRFResponse:
        """Check email and password, give access and refresh tokens."""
        user: CustomUser = kwargs["validated_data"]["user"]
        return DRFResponse(data=self.get_tokens(user), status=HTTP_200_OK)

    @action(
        methods=("POST",),
        detail=False,
        url_path="logout",
        url_name="logout",
        permission_classes=(IsAuthenticated,),
    )
    @validate_serializer_data(serializer_class=LogoutSerializer)
    def logout(self, request: DRFRequest, *args: Any, **kwargs: Any) -> DRFResponse:
        """Put the refresh token into the blacklist until it ends by itself."""
        token: RefreshToken = kwargs["validated_data"]["refresh"]
        seconds_left: int = token["exp"] - int(time.time())
        cache.set(JWT_BLACKLIST_KEY.format(jti=token["jti"]), 1, seconds_left)
        return DRFResponse(
            data={"detail": _("You have logged out.")},
            status=HTTP_200_OK,
        )

    @action(
        methods=("POST",),
        detail=False,
        url_path="password-reset",
        url_name="password-reset",
    )
    @rate_limit(scope="user_or_ip", limit=1, period="minute")
    @validate_serializer_data(serializer_class=EmailSerializer)
    def password_reset(
        self, request: DRFRequest, *args: Any, **kwargs: Any
    ) -> DRFResponse:
        """Send a code for a new password. The answer is the same for any email."""
        email: str = kwargs["validated_data"]["email"]
        user: CustomUser | None = (
            CustomUser.objects.alive().filter(email=email, is_active=True).first()
        )
        if user is not None:
            create_otp(RESET, user.email)
            send_password_reset_code.delay(user_id=user.id)
        return DRFResponse(
            data={"detail": _("If this email is registered, we sent a code to it.")},
            status=HTTP_200_OK,
        )

    @action(
        methods=("POST",),
        detail=False,
        url_path="password-reset/confirm",
        url_name="password-reset-confirm",
    )
    @validate_serializer_data(serializer_class=PasswordResetConfirmSerializer)
    def password_reset_confirm(
        self, request: DRFRequest, *args: Any, **kwargs: Any
    ) -> DRFResponse:
        """The code is right: save the new password."""
        validated_data: dict[str, Any] = kwargs["validated_data"]
        user: CustomUser = validated_data["user"]
        user.set_password(validated_data["new_password"])
        user.save(update_fields=["password", "updated_at"])
        return DRFResponse(
            data={"detail": _("The password has been changed.")},
            status=HTTP_200_OK,
        )

    @action(
        methods=("GET",),
        detail=False,
        url_path="me",
        url_name="me",
        permission_classes=(IsAuthenticated,),
    )
    def me(self, request: DRFRequest, *args: Any, **kwargs: Any) -> DRFResponse:
        """The account of the logged-in user."""
        return self.get_drf_response(
            request=request,
            data=request.user,
            serializer_class=CustomUserMeSerializer,
        )

    @me.mapping.patch
    @validate_serializer_data(serializer_class=CustomUserUpdateSerializer)
    def update_me(self, request: DRFRequest, *args: Any, **kwargs: Any) -> DRFResponse:
        """Change the name of the logged-in user."""
        user: CustomUser = request.user
        for field, value in kwargs["validated_data"].items():
            setattr(user, field, value)
        user.save()
        return self.get_drf_response(
            request=request,
            data=user,
            serializer_class=CustomUserMeSerializer,
        )

    @action(
        methods=("PATCH",),
        detail=False,
        url_path="me/language",
        url_name="me-language",
        permission_classes=(IsAuthenticated,),
    )
    @validate_serializer_data(serializer_class=LanguageSerializer)
    def change_language(
        self, request: DRFRequest, *args: Any, **kwargs: Any
    ) -> DRFResponse:
        """Save the language in the database and in Redis at once."""
        user: CustomUser = request.user
        language: str = kwargs["validated_data"]["preferred_language"]
        user.preferred_language = language
        user.save(update_fields=["preferred_language", "updated_at"])
        cache.set(
            USER_LANGUAGE_KEY.format(user_id=user.id),
            language,
            USER_LANGUAGE_TIMEOUT,
        )
        translation.activate(language)
        return DRFResponse(
            data={
                "preferred_language": language,
                "detail": _("The language has been changed."),
            },
            status=HTTP_200_OK,
        )
