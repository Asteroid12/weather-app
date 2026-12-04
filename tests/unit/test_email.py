import pytest

from tests.unit.test_advisor import FORM, Env
from tiers.advisor_app import create_app
from wx.email_service import WAITING, EmailService, address_hash
from wx.mailer import MailError


class FakeMailer:
    def __init__(self, states=None):
        self.states = dict(states or {})
        self.sent, self.verifications, self.forgotten = [], [], []
        self.fail_status = self.fail_send = False

    def status(self, email):
        if self.fail_status:
            raise MailError("Throttling")
        return self.states.get(email, "none")

    def start_verification(self, email):
        self.verifications.append(email)
        self.states[email] = "pending"

    def forget(self, email):
        self.forgotten.append(email)

    def send(self, email, subject, text, html):
        if self.fail_send:
            raise MailError("MessageRejected")
        self.sent.append({"to": [email], "subject": subject, "text": text, "html": html})
        return f"msg-{len(self.sent)}"


@pytest.fixture
def setup(fixture):
    env = Env(fixture)
    status, report = env.service.report(FORM, "1.2.3.4")
    assert status == 200
    mailer = FakeMailer()
    emails = EmailService(env.store, mailer, clock=env.clock)
    return env, report["report_key"], mailer, emails


def test_verified_address_gets_the_report(setup):
    _, key, mailer, emails = setup
    mailer.states["a@example.com"] = "verified"
    assert emails.request(key, "A@Example.com", "1.1.1.1")[:2] == (200, "sent")
    msg = mailer.sent[0]
    assert msg["to"] == ["a@example.com"]
    assert "Temperature" in msg["text"] and "Morning" in msg["html"]


def test_each_message_goes_only_to_its_requester(setup):
    _, key, mailer, emails = setup
    mailer.states.update({"a@example.com": "verified", "b@example.com": "verified"})
    emails.request(key, "a@example.com", "1.1.1.1")
    emails.request(key, "b@example.com", "2.2.2.2")
    assert [m["to"] for m in mailer.sent] == [["a@example.com"], ["b@example.com"]]


def test_new_address_starts_consent_and_sends_nothing(setup):
    _, key, mailer, emails = setup
    status, state, message = emails.request(key, "new@example.com", "1.1.1.1")[:3]
    assert (status, state, message) == (202, "waiting", WAITING)
    assert mailer.verifications == ["new@example.com"] and mailer.sent == []


def test_pending_address_waits_without_a_second_verification(setup):
    _, key, mailer, emails = setup
    emails.request(key, "new@example.com", "1.1.1.1")
    assert emails.request(key, "new@example.com", "1.1.1.1")[1] == "waiting"
    assert mailer.verifications == ["new@example.com"]


def test_confirming_then_pressing_again_sends(setup):
    _, key, mailer, emails = setup
    emails.request(key, "new@example.com", "1.1.1.1")
    mailer.states["new@example.com"] = "verified"          # the user clicked the link
    assert emails.request(key, "new@example.com", "1.1.1.1")[1] == "sent"


def test_failed_verification_restarts_once_per_period(setup):
    _, key, mailer, emails = setup
    mailer.states["x@example.com"] = "failed"
    emails.request(key, "x@example.com", "1.1.1.1")
    assert mailer.forgotten == ["x@example.com"] and mailer.verifications == ["x@example.com"]
    mailer.states["x@example.com"] = "failed"              # expired again
    emails.request(key, "x@example.com", "1.1.1.1")
    assert mailer.verifications == ["x@example.com"]       # limited: no second email within the hour


def test_send_failure_is_never_reported_as_sent(setup):
    _, key, mailer, emails = setup
    mailer.states["a@example.com"] = "verified"
    mailer.fail_send = True
    assert emails.request(key, "a@example.com", "1.1.1.1")[:2] == (502, "failed")


def test_ses_unavailable(setup):
    _, key, mailer, emails = setup
    mailer.fail_status = True
    assert emails.request(key, "a@example.com", "1.1.1.1")[:2] == (503, "failed")


@pytest.mark.parametrize("key,email,expected", [
    ("report#60616#2026-11-16#womenswear", "bad", (400, "invalid")),
    ("anything", "a@example.com", (400, "invalid")),
    ("report#99999#2026-11-16#neutral", "a@example.com", (410, "expired")),
])
def test_invalid_and_expired(setup, key, email, expected):
    _, _, _, emails = setup
    assert emails.request(key, email, "1.1.1.1")[:2] == expected


def test_per_visitor_email_limit(fixture):
    env = Env(fixture)
    _, report = env.service.report(FORM, "1.2.3.4")
    mailer = FakeMailer({"a@example.com": "verified"})
    emails = EmailService(env.store, mailer, clock=env.clock, emails_per_window=2)
    for _ in range(2):
        assert emails.request(report["report_key"], "a@example.com", "1.1.1.1")[0] == 200
    assert emails.request(report["report_key"], "a@example.com", "1.1.1.1")[:2] == (429, "rate_limited")


def test_address_is_stored_only_as_a_hash(setup):
    env, key, _, emails = setup
    emails.request(key, "new@example.com", "1.1.1.1")
    keys = " ".join(env.store._items)
    assert "new@example.com" not in keys and address_hash("new@example.com") in keys


def test_email_never_logged(setup, capsys):
    _, key, mailer, emails = setup
    mailer.states["a@example.com"] = "verified"
    emails.request(key, "a@example.com", "1.1.1.1")
    emails.request(key, "new@example.com", "1.1.1.1")
    assert "@example.com" not in capsys.readouterr().out


def test_email_routes(setup):
    env, key, mailer, emails = setup
    client = create_app(env.service, emails).test_client()
    mailer.states["a@example.com"] = "verified"
    response = client.post("/email", data={"report_key": key, "email": "a@example.com"})
    assert response.status_code == 200 and "was sent" in response.get_data(as_text=True)
    api = client.post("/api/email", json={"report_key": key, "email": "new@example.com"})
    assert api.status_code == 202 and api.get_json()["state"] == "waiting"


def test_email_html_is_escaped(setup):
    env, key, mailer, emails = setup
    report = env.store.get(key)
    report["advice"]["morning"]["road"] = "<script>x</script>"
    env.store.put(key, report, 600)
    mailer.states["a@example.com"] = "verified"
    emails.request(key, "a@example.com", "1.1.1.1")
    assert "<script>x" not in mailer.sent[0]["html"]


def test_the_whole_email_flow(setup):
    env, key, mailer, emails = setup
    client = create_app(env.service, emails).test_client()
    form = {"report_key": key, "email": "new@example.com"}

    confirm = client.post("/email", data=form).get_data(as_text=True)
    assert "Confirm your email address" in confirm
    assert "Back to your report" in confirm and 'action="/report/view"' in confirm
    assert "Suggested dressing" not in confirm                    # a separate page, not the report
    assert mailer.sent == []                                     # nothing sent before consent

    back = client.post("/report/view", data=form).get_data(as_text=True)
    assert "Suggested dressing" in back and "Send report to new@example.com" in back

    mailer.states["new@example.com"] = "verified"                # the visitor clicked the AWS link
    sent = client.post("/email", data=form).get_data(as_text=True)
    assert "Report sent" in sent and "Back to your report" in sent
    assert [m["to"] for m in mailer.sent] == [["new@example.com"]]


def test_back_never_puts_the_email_in_a_url(setup):
    env, key, _, emails = setup
    html = create_app(env.service, emails).test_client().post(
        "/email", data={"report_key": key, "email": "new@example.com"}).get_data(as_text=True)
    assert "?email=" not in html and "href='/report" not in html


@pytest.mark.parametrize("form,status", [
    ({"report_key": "report#99999#2026-11-16#neutral", "email": "a@example.com"}, 410),
    ({"report_key": "not-a-key", "email": "a@example.com"}, 410),
    ({"report_key": "report#60616#2026-11-16#womenswear", "email": "bad"}, 400),
])
def test_report_view_errors(setup, form, status):
    env, _, _, emails = setup
    assert create_app(env.service, emails).test_client().post("/report/view", data=form).status_code == status


def test_report_can_be_emailed_after_the_short_cache_expires(fixture):
    import datetime as dt
    from tests.unit.test_advisor import FakeGemini
    from wx.gemini import GeminiError
    env = Env(fixture, gemini=FakeGemini(error=GeminiError(503)))
    _, report = env.service.report(FORM, "1.2.3.4")             # a fallback report: shown 2 minutes
    env.clock.now += dt.timedelta(minutes=10)                   # the visitor took a while to confirm
    mailer = FakeMailer({"student@example.com": "verified"})
    emails = EmailService(env.store, mailer, clock=env.clock)
    assert emails.request(report["report_key"], "student@example.com", "1.1.1.1")[1] == "sent"


def test_email_field_is_required_in_the_form(setup):
    env, _, _, emails = setup
    html = create_app(env.service, emails).test_client().get("/").get_data(as_text=True)
    assert 'name="email" required' in html and "optional" not in html.lower()
