"""Server-side validation of the four form fields. Pure functions: no network, no AWS."""

from __future__ import annotations

import datetime as dt
import re
from dataclasses import dataclass

ZIP_PATTERN = re.compile(r"[0-9]{5}")  # ASCII digits only, so other scripts' digits are refused
DATE_PATTERN = re.compile(r"[0-9]{4}-[0-9]{2}-[0-9]{2}")

EMAIL_PATTERN = re.compile(r"[a-z0-9._%+-]{1,64}@[a-z0-9-]+(\.[a-z0-9-]+)*\.[a-z]{2,63}")

MAX_EMAIL_LENGTH = 254
MAX_INPUT_LENGTH = 300
WINDOW_DAYS = 7

# The form offers these values. Gemini only ever sees the clothing category, never the choice itself.
CLOTHING_CATEGORIES = {
    "woman": "womenswear",
    "man": "menswear",
    "nonbinary": "neutral",
    "prefer-not": "neutral",
}

US_ONLY_MESSAGE = ("This service covers US locations only. "
                   "Enter a five digit US ZIP code, for example 60616.")


@dataclass
class ValidationError(ValueError):
    """One rejected field. The message is fixed text and never contains the user's input."""
    field: str
    code: str
    message: str

    def __str__(self) -> str:
        return f"{self.field}: {self.code}"

def _text(raw, field: str) -> str:
    text = "" if raw is None else str(raw)
    if len(text) > MAX_INPUT_LENGTH:
        raise ValidationError(field, "too_long", "That entry is too long.")
    return text.strip()


def validate_zip(raw) -> str:
    """Exactly five ASCII digits. Everything else (other countries, ZIP+4, letters) is refused."""
    try:
        text = _text(raw, "zip")
    except ValidationError:
        raise ValidationError("zip", "too_long", US_ONLY_MESSAGE)
    if not text:
        raise ValidationError("zip", "missing", "Enter a five digit US ZIP code, for example 60616.")
    if not ZIP_PATTERN.fullmatch(text):
        raise ValidationError("zip", "not_us_zip", US_ONLY_MESSAGE)
    return text


def date_window(today: dt.date) -> tuple[dt.date, dt.date]:
    """First and last selectable date: today through today plus 6."""
    return today, today + dt.timedelta(days=WINDOW_DAYS - 1)


def validate_date(raw, today: dt.date) -> dt.date:
    """A real YYYY-MM-DD date inside the 7 day window that starts on `today`.

    `today` must be the local date at the ZIP's location, so the caller passes it in.
    """
    text = _text(raw, "date")
    if not DATE_PATTERN.fullmatch(text):
        raise ValidationError("date", "invalid", "Choose a date in the form YYYY-MM-DD.")
    try:
        value = dt.date.fromisoformat(text)
    except ValueError:
        raise ValidationError("date", "invalid", "That date does not exist.")
    first, last = date_window(today)
    if value < first:
        raise ValidationError("date", "past", "Choose today or a later date.")
    if value > last:
        raise ValidationError("date", "too_far", "Choose a date within the next 7 days.")
    return value


def validate_gender(raw) -> str:
    """One of the fixed choices, returned as a clothing category. Never free text."""
    text = _text(raw, "gender")
    if text not in CLOTHING_CATEGORIES:
        raise ValidationError("gender", "invalid", "Choose one of the listed options.")
    return CLOTHING_CATEGORIES[text]


def validate_email(raw) -> str:
    """A plausible address of limited length, normalized to lowercase."""
    text = _text(raw, "email").lower()
    if not text:
        raise ValidationError("email", "missing", "Enter an email address.")
    if len(text) > MAX_EMAIL_LENGTH or not EMAIL_PATTERN.fullmatch(text) or ".." in text:
        raise ValidationError("email", "invalid", "Enter a valid email address.")
    return text


def validate_form(fields: dict, today: dt.date) -> tuple[dict, list[ValidationError]]:
    """Check all four fields and return (clean values, errors). Every error is reported at once."""
    clean, errors = {}, []
    checks = {
        "zip": lambda: validate_zip(fields.get("zip")),
        "date": lambda: validate_date(fields.get("date"), today),
        "category": lambda: validate_gender(fields.get("gender")),
        "email": lambda: validate_email(fields.get("email")),
    }
    for name, check in checks.items():
        try:
            clean[name] = check()
        except ValidationError as err:
            errors.append(err)
    return clean, errors
