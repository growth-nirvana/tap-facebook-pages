"""Graph API calls: paced, retried, and never logging a token.

Every request sends its access token as a query parameter, so URLs are never logged whole: only
their path. Meta's throttling (codes 4, 17, 32, 613, 80001) and its transient errors (1, 2) back
off and retry, as do 5xx answers and dropped connections. Anything else raises GraphError with
Meta's code, subcode and message.
"""

from __future__ import annotations

import logging
import random
import time
from collections.abc import Iterator
from typing import Any
from urllib.parse import urlparse

import requests

GRAPH = "https://graph.facebook.com"
# The Graph API version every call uses. v26.0 was released 2026-07-29
# (https://developers.facebook.com/docs/graph-api/changelog/versions); v21.0 ends 2027-01-21.
API_VERSION = "v26.0"

# Meta's error codes that mean "later": throttling and temporary failures.
RETRY_CODES = {1, 2, 4, 17, 32, 341, 368, 613, 80001}
RETRY_STATUS = {500, 502, 503, 504}
MAX_TRIES = 8
MAX_BACKOFF = 300.0

log = logging.getLogger("tap-facebook-pages")


class GraphError(RuntimeError):
    def __init__(self, status: int, error: dict[str, Any], path: str) -> None:
        self.status = status
        self.code = error.get("code")
        self.subcode = error.get("error_subcode")
        self.message = str(error.get("message") or "")
        super().__init__(f"HTTP {status} from {path} (code {self.code}, subcode {self.subcode}): {self.message[:300]}")


class GraphClient:
    def __init__(
        self,
        *,
        api_version: str = API_VERSION,
        session: requests.Session | None = None,
        sleep: Any = time.sleep,
        max_tries: int = MAX_TRIES,
    ) -> None:
        self.api_version = api_version or API_VERSION
        self._session = session or requests.Session()
        self._sleep = sleep
        self.max_tries = max_tries
        self.calls = 0

    def url(self, path: str) -> str:
        if path.startswith("https://"):
            return path
        return f"{GRAPH}/{self.api_version}/{path.lstrip('/')}"

    def get(self, path: str, params: dict[str, Any] | None, token: str) -> dict[str, Any]:
        """GET a JSON body. `path` is relative to the version (`123/insights`) or a full paging
        URL (which carries its own query, token included)."""
        url = self.url(path)
        query = None if path.startswith("https://") else {**(params or {}), "access_token": token}
        shown = urlparse(url).path
        for attempt in range(1, self.max_tries + 1):
            self.calls += 1
            try:
                response = self._session.get(url, params=query, timeout=120)
            except (requests.ConnectionError, requests.Timeout) as exc:
                if attempt == self.max_tries:
                    raise RuntimeError(f"{type(exc).__name__} calling {shown}") from None
                self._backoff(attempt, shown, type(exc).__name__)
                continue
            try:
                body = response.json()
            except ValueError:
                body = {}
            if response.status_code < 400 and isinstance(body, dict) and "error" not in body:
                return body
            error = body.get("error") if isinstance(body, dict) else None
            error = error if isinstance(error, dict) else {"message": response.text[:300]}
            transient = response.status_code in RETRY_STATUS or error.get("code") in RETRY_CODES or bool(error.get("is_transient"))
            if transient and attempt < self.max_tries:
                self._backoff(attempt, shown, f"HTTP {response.status_code} code {error.get('code')}")
                continue
            raise GraphError(response.status_code, error, shown)
        raise AssertionError("unreachable")

    def pages(self, path: str, params: dict[str, Any] | None, token: str) -> Iterator[dict[str, Any]]:
        """Every item of a paged edge, following paging.next."""
        body = self.get(path, params, token)
        while True:
            for item in body.get("data") or []:
                if isinstance(item, dict):
                    yield item
            nxt = (body.get("paging") or {}).get("next")
            if not nxt or not body.get("data"):
                return
            body = self.get(nxt, None, token)

    def _backoff(self, attempt: int, path: str, why: str) -> None:
        delay = min(MAX_BACKOFF, 2.0**attempt) + random.uniform(0, 1)  # noqa: S311
        log.info("retrying %s after %s (attempt %s, %.0f s)", path, why, attempt, delay)
        self._sleep(delay)
