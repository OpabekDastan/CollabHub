"""One helper for every Celery email: the text comes in the user's language."""

from typing import Any, Callable

from django.conf import settings
from django.core.mail import send_mail
from django.utils import translation


def send_user_email(user: Any, build: Callable[[], tuple[str, str]]) -> str:
    """Build subject and text inside the user's language and send the email.

    build() is called after the language is switched on, so gettext inside it
    returns the translated text.
    """
    with translation.override(getattr(user, "preferred_language", None) or "en"):
        subject, message = build()
        send_mail(
            subject=str(subject),
            message=str(message),
            from_email=settings.DEFAULT_FROM_EMAIL,
            recipient_list=[user.email],
            fail_silently=False,
        )
    return f"Email '{subject}' sent to {user.email}"
