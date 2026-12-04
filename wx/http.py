"""Outside HTTP calls with a timeout and one retry. Returns None on 404, raises otherwise."""
from __future__ import annotations

import time

import requests


class UpstreamError(Exception):
    """An outside service failed. `stage` says which call, `status` the HTTP status (0 = no answer)."""

    def __init__(self, stage: str, status: int):
        super().__init__(f"{stage} failed ({status})")
        self.stage = stage
        self.status = status


def make_fetcher(timeout: float = 4.0, retries: int = 1, session=None, sleep=time.sleep):
    """Build fetch(stage, url, headers) -> parsed JSON, or None for a 404."""
    session = session or requests.Session()

    def fetch(stage: str, url: str, headers: dict | None = None):
        status = 0
        for attempt in range(retries + 1):
            try:
                response = session.get(url, headers=headers or {}, timeout=timeout)
                status = response.status_code
                if status == 200:
                    return response.json()
                if status == 404:
                    return None
                if status < 500 and status != 429:
                    break  # a client error will not fix itself
            except (requests.RequestException, ValueError):
                status = 0  # timeout, network failure, or a body that is not JSON
            if attempt < retries:
                sleep(0.5)
        raise UpstreamError(stage, status)

    return fetch
