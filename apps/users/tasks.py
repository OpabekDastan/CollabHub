"""Celery tasks of the users app"""

from celery import shared_task
from django.conf import settings
from django.core.mail import send_mail
from django.utils import translation
from django.utils.translation import gettext as _

from apps.users.models import CustomUser
from apps.users.otp import OTP_TIMEOUT, RESET, VERIFY, get_otp


def send_code_email(user: CustomUser, purpose: str)-> str:
    code: str | None = get_otp(purpose, user.email)
    if code is None:
        return f"No active code for {user.email}"

    with translation.override(user.preferred_language):
        if purpose == VERIFY:
            subject: str = _("CollabHub: confirm your email")
        else:
            subject = _("CollabHub password reset")
        message: str = _(
            "Hello, %(name)s! Your code : %(code)s. It works %(minutes)s minutes."
        ) % {
            "name": user.full_name,
            "code": code,
            "minutes": OTP_TIMEOUT // 60,
        }
        send_mail(
            subject=subject,
            message=message,
            from_email=settings.DEFAULT_FROM_EMAIL,
            recipient_list=[user.email],
        )
    return f"Code ({purpose}) sent to {user.email}"


@shared_task(name="users.send_verification_code")
def send_verification_code(user_id: int) -> str:
    """Send the code that confirms the email after registration."""
    user: CustomUser = CustomUser.objects.get(id=user_id)
    return send_code_email(user, VERIFY)


@shared_task(name="users.send_password_reset_code")
def send_password_reset_code(user_id: int) -> str:
    """Send the code for a new password."""
    user: CustomUser = CustomUser.objects.get(id=user_id)
    return send_code_email(user, RESET)
