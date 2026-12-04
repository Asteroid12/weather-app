"""Reading the Gemini key from SSM, and calling the Gemini API with a timeout."""
from __future__ import annotations

import time

import requests

GEMINI_API = "https://generativelanguage.googleapis.com/v1beta/models"


class GeminiError(Exception):
    """The API call failed. status is the HTTP status, 0 when there was no answer."""

    def __init__(self, status: int):
        super().__init__(f"gemini call failed ({status})")
        self.status = status


def make_key_provider(ssm_client, param_name: str, cache_seconds: int, clock=time.time):
    """Return get_key(). The key is read with the instance role and kept in memory briefly."""
    cache = {"value": None, "at": 0.0}

    def get_key() -> str:
        if cache["value"] and clock() - cache["at"] < cache_seconds:
            return cache["value"]
        value = ssm_client.get_parameter(Name=param_name, WithDecryption=True)["Parameter"]["Value"]
        cache.update(value=value, at=clock())
        return value

    return get_key


RETRY_STATUSES = (500, 503)   # "overloaded" errors that usually clear within a second


def make_gemini_caller(get_key, model: str, timeout: float = 12.0, session=None,
                       sleep=time.sleep, clock=time.monotonic, quick_seconds: float = 3.0):
    """Return call(body) -> response JSON. Raises GeminiError for any failure.

    One retry, only for a 500 or 503 that came back within quick_seconds, so a retry can never
    push a request past its time limit. 400/403/404/429 and timeouts are never retried.
    """
    session = session or requests.Session()
    url = f"{GEMINI_API}/{model}:generateContent"

    def call(body: dict) -> dict:
        try:
            key = get_key()
        except Exception as err:  # noqa: BLE001 - an SSM failure is a Gemini failure for us
            raise GeminiError(0) from err
        for attempt in (1, 2):
            started = clock()
            try:
                response = session.post(url, json=body, headers={"x-goog-api-key": key}, timeout=timeout)
            except requests.RequestException as err:
                raise GeminiError(0) from err
            quick = clock() - started < quick_seconds
            if response.status_code in RETRY_STATUSES and attempt == 1 and quick:
                sleep(1.0)
                continue
            if response.status_code != 200:
                raise GeminiError(response.status_code)
            try:
                return response.json()
            except ValueError as err:
                raise GeminiError(200) from err
        raise GeminiError(0)  # not reached

    return call
