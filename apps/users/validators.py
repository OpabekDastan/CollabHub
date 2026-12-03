"""Extra password rule: at least one digit and one special character."""

import re
from typing import Any

from django.core.exceptions import ValidationError
from django.utils.translation import gettext as _


class DigitAndSymbolValidator:
    """The password must have a digit and a symbol that is not a letter."""

    def validate(self, password: str, user: Any = None) -> None:
        """Raise ValidationError if a digit or a special character is missing."""
        errors: list[ValidationError] = []
        if not re.search(r"\d", password):
            errors.append(
                ValidationError(
                    _("The password must contain at least one digit."),
                    code="password_no_digit",
                )
            )
        if not re.search(r"[^A-Za-z0-9]", password):
            errors.append(
                ValidationError(
                    _("The password must contain at least one special character."),
                    code="password_no_symbol",
                )
            )
        if errors:
            raise ValidationError(errors)

    def get_help_text(self) -> str:
        """Text for the help in forms."""
        return _("Your password must contain a digit and a special character.")
