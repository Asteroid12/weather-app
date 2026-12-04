"""HTML pages for the advisor tier. Every dynamic value is escaped."""
from __future__ import annotations

import datetime as dt
from html import escape

from .render import render_html

STYLE = """<style>
body{font-family:system-ui,sans-serif;max-width:860px;margin:2rem auto;padding:0 1rem;color:#222}
table{border-collapse:collapse;width:100%;margin:1rem 0}
th,td{border:1px solid #ccc;padding:.5rem;text-align:left;vertical-align:top}
thead th{background:#f3f3f3}
.errors{background:#fde8e8;border:1px solid #e0a0a0;padding:.5rem 1rem}
.ok{background:#e8f6ea;border:1px solid #9fd0a6;padding:.5rem 1rem}
.note{background:#f5f7fb;border:1px solid #d5dbe8;padding:.5rem 1rem;font-size:.9rem}
label{display:block;margin:.6rem 0}
small{color:#555}
</style>"""

GENDERS = [("woman", "Woman"), ("man", "Man"), ("nonbinary", "Non-binary"),
           ("prefer-not", "Prefer not to say")]

PRIVACY = ("Gender only tailors the clothing suggestions. Google Gemini receives the forecast and a "
           "clothing category, never your email or ZIP code. Your email is used only to send this report.")


def _page(body: str) -> str:
    return (f"<!doctype html><html><head><meta charset='utf-8'>"
            f"<meta name='viewport' content='width=device-width, initial-scale=1'>"
            f"<title>Weather Advisor</title>{STYLE}</head><body><h1>Weather Advisor</h1>{body}</body></html>")


def form_page(now: dt.datetime, values: dict | None = None, errors: list | None = None) -> str:
    values = values or {}
    first = (now - dt.timedelta(hours=10)).date()     # covers today in every US time zone
    last = now.date() + dt.timedelta(days=7)
    error_html = ""
    if errors:
        items = "".join(f"<li>{escape(e['message'])}</li>" for e in errors)
        error_html = f"<div class='errors'><ul>{items}</ul></div>"
    options = "".join(
        f"<option value='{escape(v)}'{' selected' if values.get('gender') == v else ''}>{escape(label)}</option>"
        for v, label in GENDERS)
    return _page(f"""{error_html}
<form method="post" action="/report">
  <label>Date (within the next 7 days)
    <input type="date" name="date" required min="{first}" max="{last}" value="{escape(values.get('date', ''))}"></label>
  <label>US ZIP code
    <input name="zip" required inputmode="numeric" maxlength="5" placeholder="60616" value="{escape(values.get('zip', ''))}"></label>
  <label>Clothing suggestions for
    <select name="gender" required>{options}</select></label>
  <label>Email (we send the report here)
    <input type="email" name="email" required maxlength="254" value="{escape(values.get('email', ''))}"></label>
  <button type="submit">Get my report</button>
</form>
<p class="note">{escape(PRIVACY)} US ZIP codes only.</p>""")


def report_page(report: dict, email: str | None = None) -> str:
    """The report, with one button to email it."""
    extra = []
    if report.get("data_cache") == "stale":
        minutes = int((report.get("data_age_seconds") or 0) // 60)
        extra.append(f"<p class='note'>Weather sources are unavailable, so this uses saved data "
                     f"from {escape(str(minutes))} minutes ago.</p>")
    if report.get("advice_source") == "fallback":
        extra.append("<p class='note'>Suggestions were written by our own rules because "
                     "Gemini was unavailable.</p>")
    send = ""
    if email:
        send = f"""<form method="post" action="/email">
  <input type="hidden" name="report_key" value="{escape(report['report_key'])}">
  <input type="hidden" name="email" value="{escape(email)}">
  <button type="submit">Send report to {escape(email)}</button></form>"""
    return _page(render_html(report) + "".join(extra) + send + "<p><a href='/'>New report</a></p>")


EMAIL_TITLES = {"waiting": "Confirm your email address", "sent": "Report sent",
                "failed": "We could not send the report", "rate_limited": "Please wait a few minutes"}


def email_status_page(state: str, message: str, report_key: str, email: str) -> str:
    """Shown after pressing Send. 'Back to your report' returns to the same report
    (a POST with hidden fields, so the address never appears in a URL)."""
    back = f"""<form method="post" action="/report/view">
  <input type="hidden" name="report_key" value="{escape(report_key)}">
  <input type="hidden" name="email" value="{escape(email)}">
  <button type="submit">Back to your report</button></form>"""
    css = "ok" if state == "sent" else ("note" if state == "waiting" else "errors")
    return _page(f"<h2>{escape(EMAIL_TITLES.get(state, 'Email'))}</h2>"
                 f"<p class='{css}'>{escape(message)}</p>{back}<p><a href='/'>New report</a></p>")


def message_page(message: str) -> str:
    return _page(f"<p>{escape(message)}</p><p><a href='/'>Back</a></p>")


def email_html(report: dict) -> str:
    """The HTML body of the email: the same escaped table as the page, with simple styling."""
    return (f"<!doctype html><html><head><meta charset='utf-8'>{STYLE}</head><body>"
            f"{render_html(report)}"
            "<p><small>You received this because this address asked for the report and confirmed "
            "it with Amazon Web Services.</small></p></body></html>")
