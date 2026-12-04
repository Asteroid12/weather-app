"""The email request: consent first, then the report, only to the address that asked."""
from __future__ import annotations

import datetime as dt
import hashlib
import re

from .log import log
from .mailer import MailError
from .pages import email_html
from .render import render_text
from .validate import ValidationError, validate_email

UTC = dt.timezone.utc
REPORT_KEY = re.compile(r"report#[0-9]{5}#[0-9]{4}-[0-9]{2}-[0-9]{2}#(womenswear|menswear|neutral)")

WAITING = ("We sent a confirmation email from Amazon Web Services to this address (check your spam "
           "folder too). Click the link in it, then go back to your report and press Send report again.")


def address_hash(email: str) -> str:
    """Used in rate-limit keys so the address itself is never stored."""
    return hashlib.sha256(email.encode()).hexdigest()[:32]


class EmailService:
    def __init__(self, store, mailer, clock=lambda: dt.datetime.now(UTC),
                 emails_per_window: int = 40, window_seconds: int = 600,
                 verify_every_seconds: int = 3600):
        self.store, self.mailer, self.clock = store, mailer, clock
        self.emails_per_window, self.window_seconds = emails_per_window, window_seconds
        self.verify_every_seconds = verify_every_seconds

    def _allowed(self, key, limit, ttl):
        try:
            return self.store.increment(key, limit, ttl)
        except Exception as err:  # noqa: BLE001
            log("db_error", stage="increment", key=key.split("#")[0], message=type(err).__name__)
            return False          # fail closed: never send mail without the limits working

    def request(self, report_key: str, raw_email: str, ip: str):
        """Returns (http_status, state, message, report). state is sent, waiting, invalid,
        expired, rate_limited or failed. report is None when it could not be loaded."""
        try:
            email = validate_email(raw_email)
        except ValidationError as err:
            return 400, "invalid", err.message, None
        if not REPORT_KEY.fullmatch(report_key or ""):
            return 400, "invalid", "This report link is not valid.", None

        now = self.clock()
        window = int(now.timestamp()) // self.window_seconds
        if not self._allowed(f"rate#email#{ip}#{window}", self.emails_per_window, self.window_seconds * 2):
            log("rate_limited", kind="email")
            return 429, "rate_limited", "Too many email requests from your network. Please wait a few minutes.", None

        try:
            report = self.store.get(f"keep#{report_key}") or self.store.get(report_key)
        except Exception:  # noqa: BLE001
            report = None
        if not report:
            return 410, "expired", "This report has expired. Please create it again, then press the button.", None

        try:
            state = self.mailer.status(email)
        except MailError as err:
            log("email_error", stage="status", reason=str(err))
            return 503, "failed", "The email service is unavailable right now. Please try again later.", report

        if state == "verified":
            subject = f"Weather report for {report['city']}, {report['state']} on {report['date']}"
            try:
                message_id = self.mailer.send(email, subject, render_text(report), email_html(report))
            except MailError as err:
                log("email_error", stage="send", reason=str(err))
                return 502, "failed", "We could not send the email. Please try again later.", report
            log("email_sent", message_id=message_id)
            return 200, "sent", "The report was sent to your email address.", report

        if state == "pending":
            return 202, "waiting", WAITING, report

        # none or failed: (re)start verification, at most once per address per period
        if not self._allowed(f"verify#{address_hash(email)}", 1, self.verify_every_seconds):
            return 202, "waiting", WAITING, report
        try:
            if state == "failed":
                self.mailer.forget(email)
            self.mailer.start_verification(email)
        except MailError as err:
            log("email_error", stage="verify", reason=str(err))
            return 503, "failed", "The email service is unavailable right now. Please try again later.", report
        log("email_verification_started")
        return 202, "waiting", WAITING, report
