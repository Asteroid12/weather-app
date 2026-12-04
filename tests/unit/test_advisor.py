import json
import threading

import pytest

from tests.unit.test_facts_service import START, Clock, FakeFetch
from tiers.advisor_app import create_app as create_advisor
from tiers.data_app import create_app as create_data
from wx.advisor_service import AdvisorService, AdvisorSettings, visitor_ip
from wx.facts_service import FactsService
from wx.gemini import GeminiError
from wx.store import MemoryStore

GOOD = {p: {"road": "Roads will be dry.", "dressing": "Wear a warm coat.",
            "accessories": "Carry gloves."} for p in ("morning", "night")}
FORM = {"zip": "60616", "date": "2026-11-16", "gender": "woman", "email": "Student@Example.com"}


class FakeGemini:
    def __init__(self, reply=None, error=None):
        self.reply, self.error, self.bodies = reply or GOOD, error, []

    def __call__(self, body):
        self.bodies.append(body)
        if self.error:
            raise self.error
        text = self.reply if isinstance(self.reply, str) else json.dumps(self.reply)
        return {"candidates": [{"content": {"parts": [{"text": text}]}}]}


class Env:
    def __init__(self, fixture, gemini=None, **settings):
        self.clock = Clock()
        self.fetch = FakeFetch(fixture)
        data = create_data(FactsService(self.fetch, MemoryStore(clock=self.clock.epoch),
                                        "test", clock=self.clock)).test_client()
        self.data_calls = 0

        def get_facts(zip_code, date):
            self.data_calls += 1
            r = data.get(f"/facts?zip={zip_code}&date={date}")
            return r.status_code, r.get_json()

        self.gemini = gemini or FakeGemini()
        self.store = MemoryStore(clock=self.clock.epoch)
        self.service = AdvisorService(get_facts, self.store, self.gemini,
                                      AdvisorSettings(**settings), clock=self.clock)
        self.client = create_advisor(self.service).test_client()


@pytest.fixture
def env(fixture):
    return Env(fixture)


# ---- the service ---------------------------------------------------------------------------
def test_report_with_gemini_advice(env):
    status, report = env.service.report(FORM, "1.2.3.4")
    assert status == 200 and report["advice_source"] == "gemini"
    assert report["advice"] == GOOD and report["saved"] is False
    assert report["periods"]["morning"]["items"]["temperature"]["status"] == "ok"
    assert "email" not in json.dumps(report).lower()


def test_prompt_never_contains_email_zip_or_gender(env):
    env.service.report(FORM, "1.2.3.4")
    sent = json.dumps(env.gemini.bodies[0])
    for private in ("student@example.com", "60616", "Chicago", "woman"):
        assert private.lower() not in sent.lower()
    assert "womenswear" in sent


def test_saved_report_makes_no_new_calls(env):
    env.service.report(FORM, "1.2.3.4")
    status, report = env.service.report(FORM, "5.6.7.8")
    assert status == 200 and report["saved"] is True
    assert env.data_calls == 1 and len(env.gemini.bodies) == 1


@pytest.mark.parametrize("error", [GeminiError(429), GeminiError(0), GeminiError(403)])
def test_gemini_failure_falls_back_and_is_counted(fixture, error):
    e = Env(fixture, gemini=FakeGemini(error=error))
    status, report = e.service.report(FORM, "1.2.3.4")
    assert status == 200 and report["advice_source"] == "fallback"
    assert report["fallback_reason"] == "gemini_error"
    assert e.store.get(f"count#gemini_fail#{START.date().isoformat()}") == 1


@pytest.mark.parametrize("reply", ["not json", {"morning": GOOD["morning"]},
                                   {p: {"road": "It is 35 F.", "dressing": "x x", "accessories": "y y"}
                                    for p in ("morning", "night")}])
def test_unusable_answer_falls_back(fixture, reply):
    e = Env(fixture, gemini=FakeGemini(reply=reply))
    assert e.service.report(FORM, "1.2.3.4")[1]["advice_source"] == "fallback"


def test_daily_cap_uses_fallback_without_calling_gemini(fixture):
    e = Env(fixture, daily_cap=1)
    e.service.report(FORM, "1.2.3.4")
    status, report = e.service.report({**FORM, "zip": "60616", "gender": "man"}, "1.2.3.4")
    assert report["advice_source"] == "fallback" and report["fallback_reason"] == "daily_cap"
    assert len(e.gemini.bodies) == 1


def test_cap_counter_is_atomic_under_racing_requests():
    store = MemoryStore()
    results = []
    threads = [threading.Thread(target=lambda: results.append(store.increment("cap#x", 10, 60)))
               for _ in range(50)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert results.count(True) == 10


def test_rate_limit_counts_only_new_reports(fixture):
    e = Env(fixture, reports_per_window=1)
    assert e.service.report(FORM, "1.2.3.4")[0] == 200
    assert e.service.report(FORM, "1.2.3.4")[0] == 200            # saved: not counted
    status, body = e.service.report({**FORM, "gender": "man"}, "1.2.3.4")
    assert status == 429 and body["error"] == "rate_limited"
    assert e.service.report({**FORM, "gender": "man"}, "9.9.9.9")[0] == 200   # other visitor


def test_invalid_input_makes_no_outside_calls(env):
    status, body = env.service.report({**FORM, "zip": "M5V 3L9", "gender": "x"}, "1.2.3.4")
    assert status == 400 and {e["field"] for e in body["errors"]} == {"zip", "gender"}
    assert env.data_calls == 0 and env.gemini.bodies == []


@pytest.mark.parametrize("email", ["", "   ", "bad"])
def test_email_is_required(env, email):
    status, body = env.service.report({**FORM, "email": email}, "1.2.3.4")
    assert status == 400 and body["errors"][0]["field"] == "email"
    assert env.data_calls == 0


def test_zip_not_found_and_weather_down(env):
    env.fetch.missing.add("zip_lookup")
    status, body = env.service.report(FORM, "1.2.3.4")
    assert status == 404 and body["message"] == "ZIP code not found."
    assert env.gemini.bodies == []
    env.fetch.missing.clear()
    env.fetch.fail.update({"nws_grid", "open_meteo"})
    status, body = env.service.report(FORM, "1.2.3.4")
    assert status == 502 and body["error"] == "weather_unavailable"


def test_data_tier_unreachable(fixture):
    e = Env(fixture)
    e.service.get_facts = lambda z, d: (0, None)
    assert e.service.report(FORM, "1.2.3.4")[0] == 502


def test_email_and_gender_never_logged(env, capsys):
    env.service.report(FORM, "1.2.3.4")
    env.service.report({**FORM, "email": "bad"}, "1.2.3.4")
    out = capsys.readouterr().out.lower()
    assert "student@example.com" not in out and "woman" not in out and "womenswear" not in out


@pytest.mark.parametrize("header,remote,expected", [
    ("1.1.1.1", "10.0.0.5", "1.1.1.1"),
    ("6.6.6.6, 1.1.1.1", "10.0.0.5", "1.1.1.1"),     # a forged first entry is ignored
    (None, "10.0.0.5", "10.0.0.5"),
])
def test_visitor_ip(header, remote, expected):
    assert visitor_ip(header, remote) == expected


# ---- the web pages -------------------------------------------------------------------------
def test_form_page(env):
    html = env.client.get("/").get_data(as_text=True)
    assert "<form" in html and 'name="gender"' in html and "never your email" in html


def test_report_page(env):
    response = env.client.post("/report", data=FORM)
    html = response.get_data(as_text=True)
    assert response.status_code == 200
    assert "Morning" in html and "Night" in html and "Suggested dressing" in html
    assert "Send report to student@example.com" in html


def test_bad_input_is_echoed_escaped(env):
    response = env.client.post("/report", data={**FORM, "zip": "<script>x</script>",
                                                "email": "<b>@x.com"})
    html = response.get_data(as_text=True)
    assert response.status_code == 400
    assert "<script>x" not in html and "&lt;script&gt;" in html
    assert "US locations only" in html


def test_api_report_json(env):
    response = env.client.post("/api/report", json=FORM)
    assert response.status_code == 200 and response.get_json()["advice_source"] == "gemini"
    assert env.client.post("/api/report", json={**FORM, "zip": "1234"}).status_code == 400


def test_health(env):
    assert env.client.get("/health").get_json() == {"service": "advisor", "ok": True}
