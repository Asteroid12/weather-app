import pytest

from tests.unit.test_advisor import FORM, Env, FakeGemini
from wx.gemini import GeminiError, make_gemini_caller


class Response:
    def __init__(self, status, body=None):
        self.status_code, self._body = status, body or {"ok": True}

    def json(self):
        return self._body


class Session:
    def __init__(self, statuses):
        self.statuses, self.calls = list(statuses), 0

    def post(self, url, json, headers, timeout):
        self.calls += 1
        return Response(self.statuses.pop(0))


def caller(statuses, slow=False):
    session, sleeps = Session(statuses), []
    ticks = iter([0, 10, 10, 20] if slow else [0, 0.2, 1.2, 1.4])
    call = make_gemini_caller(lambda: "k", "m", session=session,
                              sleep=sleeps.append, clock=lambda: next(ticks))
    return call, session, sleeps


def test_quick_503_is_retried_once_and_recovers():
    call, session, sleeps = caller([503, 200])
    assert call({}) == {"ok": True}
    assert session.calls == 2 and sleeps == [1.0]


def test_two_503s_give_up():
    call, session, _ = caller([503, 503])
    with pytest.raises(GeminiError) as err:
        call({})
    assert err.value.status == 503 and session.calls == 2


@pytest.mark.parametrize("status", [400, 403, 404, 429])
def test_other_errors_are_not_retried(status):
    call, session, sleeps = caller([status])
    with pytest.raises(GeminiError):
        call({})
    assert session.calls == 1 and sleeps == []


def test_slow_503_is_not_retried():
    call, session, _ = caller([503], slow=True)
    with pytest.raises(GeminiError):
        call({})
    assert session.calls == 1


def test_fallback_report_is_kept_only_briefly(fixture):
    import datetime as dt
    e = Env(fixture, gemini=FakeGemini(error=GeminiError(503)))
    assert e.service.report(FORM, "1.2.3.4")[1]["advice_source"] == "fallback"
    e.gemini.error = None                                   # Gemini recovers
    e.clock.now += dt.timedelta(seconds=121)                # past the 2 minute fallback lifetime
    status, report = e.service.report(FORM, "1.2.3.4")
    assert report["advice_source"] == "gemini" and report["saved"] is False


def test_good_report_is_still_kept_for_30_minutes(fixture):
    import datetime as dt
    e = Env(fixture)
    e.service.report(FORM, "1.2.3.4")
    e.clock.now += dt.timedelta(seconds=121)
    assert e.service.report(FORM, "1.2.3.4")[1]["saved"] is True
