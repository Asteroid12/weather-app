import pytest

from tests.unit.test_facts_service import Clock, FakeFetch
from tiers.data_app import create_app
from wx.facts_service import FactsService
from wx.store import MemoryStore
from wx.validate import US_ONLY_MESSAGE


@pytest.fixture
def client_and_fetch(fixture):
    clock = Clock()
    fetch = FakeFetch(fixture)
    service = FactsService(fetch, MemoryStore(clock=clock.epoch), "test-agent", clock=clock)
    return create_app(service).test_client(), fetch


def test_health(client_and_fetch):
    client, _ = client_and_fetch
    assert client.get("/health").get_json() == {"service": "weather-data", "ok": True}


def test_facts_ok(client_and_fetch):
    client, _ = client_and_fetch
    response = client.get("/facts?zip=60616&date=2026-11-16")
    assert response.status_code == 200
    assert response.get_json()["facts"]["state"] == "IL"


def test_non_us_code_is_400_with_us_only_message(client_and_fetch):
    client, fetch = client_and_fetch
    response = client.get("/facts?zip=M5V%203L9&date=2026-11-16")
    assert response.status_code == 400
    assert response.get_json()["message"] == US_ONLY_MESSAGE
    assert "M5V" not in response.get_data(as_text=True)
    assert fetch.calls == []


def test_unknown_zip_is_404(client_and_fetch):
    client, fetch = client_and_fetch
    fetch.missing.add("zip_lookup")
    response = client.get("/facts?zip=00000&date=2026-11-16")
    assert response.status_code == 404
    assert response.get_json()["error"] == "zip_not_found"


def test_weather_down_is_503(client_and_fetch):
    client, fetch = client_and_fetch
    fetch.fail.update({"nws_grid", "open_meteo"})
    assert client.get("/facts?zip=60616&date=2026-11-16").status_code == 503
