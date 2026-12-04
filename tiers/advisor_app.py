"""Advisor tier: the form, the report page, Gemini advice, and (Phase 4) email."""
from __future__ import annotations

import datetime as dt
import os

from flask import Flask, jsonify, request

from wx.advisor_service import AdvisorService, AdvisorSettings, make_data_client, visitor_ip
from wx.email_service import EmailService
from wx.mailer import SesMailer
from wx.gemini import make_gemini_caller, make_key_provider
from wx.pages import email_status_page, form_page, message_page, report_page
from wx.validate import ValidationError, validate_email
from wx.store import DynamoStore, MemoryStore

UTC = dt.timezone.utc


def create_app(service: AdvisorService, emails: EmailService | None = None) -> Flask:
    app = Flask(__name__)
    app.config["MAX_CONTENT_LENGTH"] = 16 * 1024   # the form is tiny; refuse large bodies

    def ip():
        return visitor_ip(request.headers.get("X-Forwarded-For"), request.remote_addr)

    @app.get("/health")
    def health():
        return jsonify(service="advisor", ok=True)

    @app.get("/")
    def index():
        return form_page(service.clock())

    @app.post("/report")
    def report():
        fields = {k: request.form.get(k, "") for k in ("zip", "date", "gender", "email")}
        status, body = service.report(fields, ip())
        if status == 200:
            email = fields["email"].strip().lower() or None
            return report_page(body, email if email and "email" not in {
                e["field"] for e in body.get("errors", [])} else None)
        if status == 400:
            values = {k: v for k, v in fields.items()}
            return form_page(service.clock(), values, body["errors"]), 400
        return message_page(body.get("message", "Something went wrong.")), status

    @app.post("/api/report")
    def api_report():
        fields = request.get_json(silent=True) or {}
        status, body = service.report(fields, ip())
        return jsonify(body), status

    @app.post("/email")
    def email():
        if emails is None:
            return message_page("Email delivery is not set up."), 501
        key, address = request.form.get("report_key", ""), request.form.get("email", "")
        status, state, message, report = emails.request(key, address, ip())
        if report is None:                       # bad address, bad key, expired, or rate limited
            return message_page(message), status
        return email_status_page(state, message, key, address.strip().lower()), status

    @app.post("/report/view")
    def report_view():
        try:
            address = validate_email(request.form.get("email", ""))
        except ValidationError as err:
            return message_page(err.message), 400
        report = service.saved_report(request.form.get("report_key", ""))
        if report is None:
            return message_page("This report has expired. Please create it again."), 410
        return report_page(report, address)

    @app.post("/api/email")
    def api_email():
        if emails is None:
            return jsonify(state="failed", message="Email delivery is not set up."), 501
        data = request.get_json(silent=True) or {}
        status, state, message, _ = emails.request(data.get("report_key", ""), data.get("email", ""), ip())
        return jsonify(state=state, message=message), status

    return app


def service_from_env() -> AdvisorService:
    region = os.environ.get("AWS_REGION", "us-east-2")
    table = os.environ.get("ADVISOR_TABLE")
    store = DynamoStore(table, region) if table else MemoryStore()
    model = os.environ.get("GEMINI_MODEL", "gemini-3.1-flash-lite")
    if os.environ.get("GEMINI_API_KEY"):            # local development only
        get_key = lambda: os.environ["GEMINI_API_KEY"]  # noqa: E731
    else:
        import boto3
        get_key = make_key_provider(boto3.client("ssm", region_name=region),
                                    os.environ["GEMINI_KEY_PARAM"],
                                    int(os.environ.get("KEY_CACHE_SECONDS", "60")))
    settings = AdvisorSettings(
        model=model,
        daily_cap=int(os.environ.get("GEMINI_DAILY_CAP", "150")),
        reports_per_window=int(os.environ.get("REPORTS_PER_VISITOR", "60")),
        window_seconds=int(os.environ.get("RATE_WINDOW_SECONDS", "600")),
        report_cache_seconds=int(os.environ.get("REPORT_CACHE_SECONDS", "1800")),
        fallback_cache_seconds=int(os.environ.get("FALLBACK_CACHE_SECONDS", "120")),
    )
    return AdvisorService(make_data_client(os.environ["DATA_URL"]), store,
                          make_gemini_caller(get_key, model), settings)


def emails_from_env(service: AdvisorService) -> EmailService | None:
    sender = os.environ.get("SES_SENDER")
    if not sender:
        return None
    import boto3
    mailer = SesMailer(boto3.client("sesv2", region_name=os.environ.get("AWS_REGION", "us-east-2")), sender)
    return EmailService(service.store, mailer,
                        emails_per_window=int(os.environ.get("EMAILS_PER_VISITOR", "40")),
                        window_seconds=int(os.environ.get("RATE_WINDOW_SECONDS", "600")),
                        verify_every_seconds=int(os.environ.get("VERIFY_EVERY_SECONDS", "3600")))


if __name__ == "__main__":
    from waitress import serve
    advisor = service_from_env()
    serve(create_app(advisor, emails_from_env(advisor)), host="0.0.0.0",
          port=int(os.environ.get("PORT", "3000")))
