"""Socrata client: SODA3 primary, SODA2 fallback, retries, keyset paging.

Request formats follow docs/socrata_notes.md. The app token is never logged.
"""

import logging
import random
import re
import time
from collections.abc import Callable, Iterator

import httpx
from tenacity import (
    RetryError,
    Retrying,
    retry_if_exception_type,
    stop_after_attempt,
)

from crash_geocoder import config

log = logging.getLogger(__name__)


class RetryableError(Exception):
    def __init__(self, msg: str, retry_after: float | None = None):
        super().__init__(msg)
        self.retry_after = retry_after


class SocrataError(Exception):
    """Non-retryable HTTP error (status + truncated body)."""

    def __init__(self, status: int, body: str):
        super().__init__(f"HTTP {status}: {body[:500]}")
        self.status = status


class RetriesExhausted(Exception):
    pass


def _parse_retry_after(value: str | None) -> float | None:
    try:
        return float(value) if value else None
    except ValueError:
        return None


class SocrataClient:
    def __init__(self, token: str | None = None, *, client: httpx.Client | None = None,
                 sleep: Callable[[float], None] = time.sleep, max_retries: int | None = None):
        self.token = token if token is not None else config.get_app_token()
        self.http = client or httpx.Client(
            timeout=httpx.Timeout(30, read=120), base_url=f"https://{config.SOCRATA_DOMAIN}"
        )
        self._sleep = sleep
        self.max_retries = max_retries or config.MAX_RETRIES
        self.api_used: str | None = None
        self.retries = 0
        self.rate_limited = 0

    # -- retry plumbing -------------------------------------------------
    def _wait(self, retry_state) -> float:
        exc = retry_state.outcome.exception()
        attempt = retry_state.attempt_number
        delay = min(60.0, 2.0 ** attempt) + random.uniform(0, 1)
        if isinstance(exc, RetryableError) and exc.retry_after is not None:
            delay = exc.retry_after
        return delay

    def _send(self, method: str, url: str, **kw) -> list[dict]:
        headers = {"X-App-Token": self.token} if self.token else {}
        try:
            resp = self.http.request(method, url, headers=headers, **kw)
        except (httpx.TimeoutException, httpx.TransportError) as e:
            raise RetryableError(f"{type(e).__name__}") from e
        if resp.status_code == 429 or resp.status_code >= 500:
            if resp.status_code == 429:
                self.rate_limited += 1
            raise RetryableError(
                f"HTTP {resp.status_code}", _parse_retry_after(resp.headers.get("Retry-After"))
            )
        if resp.status_code >= 400:
            raise SocrataError(resp.status_code, resp.text)
        return resp.json()

    def _request(self, method: str, url: str, **kw) -> list[dict]:
        def before_sleep(rs):
            self.retries += 1
            log.warning("retry %d after %s", rs.attempt_number, rs.outcome.exception())

        retrying = Retrying(
            retry=retry_if_exception_type(RetryableError),
            stop=stop_after_attempt(self.max_retries),
            wait=self._wait,
            sleep=self._sleep,
            before_sleep=before_sleep,
        )
        try:
            return retrying(self._send, method, url, **kw)
        except RetryError as e:
            raise RetriesExhausted(str(e.last_attempt.exception())) from e

    # -- public API -----------------------------------------------------
    def query(self, dataset_id: str, soql: str) -> list[dict]:
        if self.token:
            try:
                rows = self._request(
                    "POST", f"/api/v3/views/{dataset_id}/query.json",
                    json={"query": soql, "includeSystem": False, "includeSynthetic": False},
                )
                self._note_api("SODA3")
                return rows
            except RetriesExhausted as e:
                log.warning("SODA3 failed after retries (%s); falling back to SODA2", e)
            # SocrataError (incl. 403 with token) propagates: fail loudly.
        else:
            log.warning("no app token; using SODA2")
        rows = self._request("GET", f"/resource/{dataset_id}.json", params=soql_to_soda2(soql))
        self._note_api("SODA2")
        return rows

    def _note_api(self, name: str) -> None:
        if self.api_used != name:
            log.info("using %s", name)
            self.api_used = name

    def iter_pages(self, dataset_id: str, select: str, where: str | None = None,
                   page_size: int = config.PAGE_SIZE, start_after_id: str | None = None,
                   id_field: str = ":id") -> Iterator[tuple[list[dict], str | None]]:
        """Keyset pagination on :id. Yields (rows, last_id).

        With includeSystem=false the API drops system fields unless aliased, so `select` must
        expose :id under `id_field` (e.g. ":id AS socrata_id" with id_field="socrata_id").
        """
        last = start_after_id
        page = 0
        while True:
            conds = []
            if last is not None:
                conds.append(f":id > '{last}'")
            if where:
                conds.append(f"({where})")
            soql = f"SELECT {select}"
            if conds:
                soql += " WHERE " + " AND ".join(conds)
            soql += f" ORDER BY :id LIMIT {page_size}"
            t0 = time.monotonic()
            rows = self.query(dataset_id, soql)
            page += 1
            log.info("page %d: %d rows in %.1fs", page, len(rows), time.monotonic() - t0)
            if not rows:
                return
            last = rows[-1][id_field]
            yield rows, last
            if len(rows) < page_size:
                return


_CLAUSE = re.compile(
    r"^\s*SELECT\s+(?P<select>.+?)"
    r"(?:\s+WHERE\s+(?P<where>.+?))?"
    r"(?:\s+ORDER\s+BY\s+(?P<order>.+?))?"
    r"(?:\s+LIMIT\s+(?P<limit>\d+))?\s*$",
    re.IGNORECASE | re.DOTALL,
)


def soql_to_soda2(soql: str) -> dict[str, str]:
    m = _CLAUSE.match(soql)
    if not m:
        raise ValueError(f"cannot translate SoQL to SODA2: {soql[:200]}")
    keys = {"select": "$select", "where": "$where", "order": "$order", "limit": "$limit"}
    return {keys[k]: v for k, v in m.groupdict().items() if v}
