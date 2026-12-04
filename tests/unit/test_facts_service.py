import copy
import datetime as dt

import pytest

from wx.facts import NWS, OPEN_METEO
from wx.facts_service import FactsError, FactsService
from wx.http import UpstreamError
from wx.store import MemoryStore
from wx.validate import ValidationError

UTC = dt.timezone.utc
START = dt.datetime(2026, 11, 15, 20, tzinfo=UTC)   # when the fixtures were recorded


class Clock:
    def __init__(self, now=START):
        self.now = now

    def __call__(self):
        return self.now

    def epoch(self):
        return self.now.timestamp()


class FakeFetch:
    STAGES = {"zip_lookup": "zip_60616.json", "nws_points": "nws_points_60616.json",
              "nws_grid": "nws_griddata_60616.json", "open_meteo": "openmeteo_60616.json"}

    def __init__(self, fixture):
        self.fixture, self.calls, self.fail, self.missing = fixture, [], set(), set()

    def __call__(self, stage, url, headers=None):
        self.calls.append(stage)
        if stage in self.fail:
            raise UpstreamError(stage, 503)
        if stage in self.missing:
            return None
        return copy.deepcopy(self.fixture(self.STAGES[stage]))


class BrokenStore:
    def get(self, key):
        raise RuntimeError("table unreachable")

    def put(self, key, value, ttl):
        raise RuntimeError("table unreachable")


@pytest.fixture
def env(fixture):
    clock = Clock()
    fetch = FakeFetch(fixture)
    service = FactsService(fetch, MemoryStore(clock=clock.epoch), "test-agent", clock=clock)
    return service, fetch, clock


def test_miss_then_hit(env):
    service, fetch, _ = env
    first = service.get("60616", "2026-11-16")
    assert first["cache"] == "miss"
    assert first["facts"]["periods"]["morning"]["status"] == "ok"
    calls = len(fetch.calls)
    second = service.get("60616", "2026-11-16")
    assert second["cache"] == "hit" and len(fetch.calls) == calls   # no new outside calls


@pytest.mark.parametrize("bad", ["M5V 3L9", "SW1A 1AA", "1234", "abcde", ""])
def test_non_us_code_makes_no_outside_call(env, bad):
    service, fetch, _ = env
    with pytest.raises(ValidationError):
        service.get(bad, "2026-11-16")
    assert fetch.calls == []


@pytest.mark.parametrize("bad", ["2026-02-30", "16/11/2026", "2026-12-30", "2026-11-01"])
def test_bad_date_makes_no_outside_call(env, bad):
    service, fetch, _ = env
    with pytest.raises(ValidationError):
        service.get("60616", bad)
    assert fetch.calls == []


def test_exact_window_uses_local_date(env):
    service, _, _ = env
    # 2026-11-22 passes the coarse UTC check but is day 8 in Chicago (local today is 2026-11-15).
    with pytest.raises(ValidationError) as err:
        service.get("60616", "2026-11-22")
    assert err.value.code == "too_far"


def test_zip_not_found_stops_early(env):
    service, fetch, _ = env
    fetch.missing.add("zip_lookup")
    with pytest.raises(FactsError) as err:
        service.get("00000", "2026-11-16")
    assert (err.value.status, err.value.code) == (404, "zip_not_found")
    assert fetch.calls == ["zip_lookup"]


def test_no_nws_coverage(env):
    service, fetch, _ = env
    fetch.missing.add("nws_points")
    fetch.fail.add("open_meteo")
    with pytest.raises(FactsError) as err:
        service.get("60616", "2026-11-16")
    assert err.value.code == "weather_unavailable"


def test_nws_down_uses_open_meteo_and_says_so(env):
    service, fetch, _ = env
    fetch.fail.add("nws_grid")
    facts = service.get("60616", "2026-11-16")["facts"]
    assert facts["sources"] == {NWS: "unavailable", OPEN_METEO: "ok"}
    assert facts["periods"]["morning"]["items"]["temperature"]["source"] == OPEN_METEO


def test_points_down_takes_time_zone_from_open_meteo(env):
    service, fetch, _ = env
    fetch.fail.add("nws_points")
    facts = service.get("60616", "2026-11-16")["facts"]
    assert facts["time_zone"] == "America/Chicago"
    assert "nws_grid" not in fetch.calls


def test_both_sources_down_without_cache_is_503(env):
    service, fetch, _ = env
    fetch.fail.update({"nws_grid", "open_meteo"})
    with pytest.raises(FactsError) as err:
        service.get("60616", "2026-11-16")
    assert err.value.status == 503


def test_both_sources_down_with_old_cache_is_stale(env):
    service, fetch, clock = env
    service.get("60616", "2026-11-16")
    clock.now = START + dt.timedelta(hours=2)          # past fresh (1 h), within stale (6 h)
    fetch.fail.update({"zip_lookup"})
    answer = service.get("60616", "2026-11-16")
    assert answer["cache"] == "stale" and answer["age_seconds"] == 7200


def test_partial_result_refreshes_sooner(env):
    service, fetch, clock = env
    fetch.fail.add("nws_grid")
    service.get("60616", "2026-11-16")
    clock.now = START + dt.timedelta(minutes=11)        # past the 10 minute partial freshness
    fetch.fail.clear()
    answer = service.get("60616", "2026-11-16")
    assert answer["cache"] == "miss"
    assert answer["facts"]["sources"][NWS] == "ok"


def test_storage_failure_never_blocks_a_forecast(fixture):
    clock = Clock()
    service = FactsService(FakeFetch(fixture), BrokenStore(), "test-agent", clock=clock)
    assert service.get("60616", "2026-11-16")["cache"] == "miss"
