"""Typed client for an Epicor Kinetic-style REST v2 (OData) API.

What it handles:

* Authentication: the ``X-API-Key`` header plus either HTTP Basic credentials
  or a bearer token, which is how Kinetic's v2 API is called.
* Paging: follows ``@odata.nextLink`` when the server pages, and pages with
  ``$top``/``$skip`` when it doesn't (BAQs usually don't). Both can happen in
  the same call.
* Retries: 429, 502, 503, 504 and dropped connections are retried with
  exponential backoff and jitter, and ``Retry-After`` is honored up to a cap.
  Authentication and other 4xx errors fail at once, because retrying them
  only hides the problem.
* Counters for requests, retries and pages, so a load can report what it did.

Credentials are never logged.
"""

from __future__ import annotations

import logging
import os
import random
import time
from collections.abc import Callable, Iterator, Mapping, Sequence
from dataclasses import dataclass, field
from datetime import date, datetime
from email.utils import parsedate_to_datetime
from typing import Any, Literal
from urllib.parse import quote, urljoin

import requests

log = logging.getLogger(__name__)

Row = dict[str, Any]
RETRYABLE_STATUS = frozenset({429, 500, 502, 503, 504})


# ---- errors ------------------------------------------------------------------

class EpicorError(Exception):
    """Base class for client errors."""


class EpicorHTTPError(EpicorError):
    def __init__(self, status: int, message: str, url: str):
        super().__init__(f"HTTP {status} from {url}: {message}")
        self.status = status
        self.message = message
        self.url = url


class EpicorAuthError(EpicorHTTPError):
    """401 or 403: bad API key, bad credentials, or no access to the service."""


class EpicorRetryError(EpicorError):
    """A request kept failing after every retry."""


# ---- configuration ---------------------------------------------------------

@dataclass(frozen=True)
class EpicorConfig:
    """Connection settings. ``base_url`` is the server plus app instance,
    e.g. ``https://erp.example.com/KineticLive``."""

    base_url: str
    company: str
    api_key: str
    username: str | None = None
    password: str | None = field(default=None, repr=False)
    bearer_token: str | None = field(default=None, repr=False)
    timeout: float = 60.0
    page_size: int = 1000
    max_retries: int = 5
    backoff_base: float = 0.5
    backoff_max: float = 30.0
    verify_tls: bool = True

    @classmethod
    def from_env(cls, prefix: str = "EPICOR_", **overrides: Any) -> "EpicorConfig":
        """Read EPICOR_BASE_URL, EPICOR_COMPANY, EPICOR_API_KEY and either
        EPICOR_USERNAME/EPICOR_PASSWORD or EPICOR_BEARER_TOKEN."""
        env = os.environ
        missing = [k for k in ("BASE_URL", "COMPANY", "API_KEY") if not env.get(prefix + k)]
        if missing:
            raise EpicorError("Missing settings: " + ", ".join(prefix + m for m in missing))
        values: dict[str, Any] = {
            "base_url": env[prefix + "BASE_URL"].rstrip("/"),
            "company": env[prefix + "COMPANY"],
            "api_key": env[prefix + "API_KEY"],
            "username": env.get(prefix + "USERNAME"),
            "password": env.get(prefix + "PASSWORD"),
            "bearer_token": env.get(prefix + "BEARER_TOKEN"),
        }
        if env.get(prefix + "PAGE_SIZE"):
            values["page_size"] = int(env[prefix + "PAGE_SIZE"])
        values.update(overrides)
        return cls(**values)


@dataclass
class ClientStats:
    requests: int = 0
    retries: int = 0
    pages: int = 0
    rows: int = 0

    def snapshot(self) -> "ClientStats":
        return ClientStats(self.requests, self.retries, self.pages, self.rows)

    def since(self, earlier: "ClientStats") -> "ClientStats":
        return ClientStats(self.requests - earlier.requests, self.retries - earlier.retries,
                           self.pages - earlier.pages, self.rows - earlier.rows)


# ---- OData helpers ---------------------------------------------------------

def odata_literal(value: Any) -> str:
    """Format a Python value as an OData v4 literal for ``$filter``."""
    if value is None:
        return "null"
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, datetime):
        return value.strftime("%Y-%m-%dT%H:%M:%SZ")
    if isinstance(value, date):
        return value.strftime("%Y-%m-%dT00:00:00Z")
    if isinstance(value, (int, float)):
        return repr(value)
    return "'" + str(value).replace("'", "''") + "'"


Op = Literal["eq", "ne", "gt", "ge", "lt", "le"]


def where(field_name: str, op: Op, value: Any) -> str:
    """One comparison, e.g. ``where("ClockInDate", "ge", date(2026, 11, 1))``."""
    return f"{field_name} {op} {odata_literal(value)}"


def all_of(*clauses: str | None) -> str | None:
    parts = [c for c in clauses if c]
    return " and ".join(parts) if parts else None


# ---- client ----------------------------------------------------------------

class EpicorClient:
    """Read data from business-object services and BAQs.

    >>> client = EpicorClient(EpicorConfig.from_env())
    >>> for part in client.get_entity_set("Erp.BO.PartSvc", "Parts", select=["PartNum"]):
    ...     ...
    """

    def __init__(self, config: EpicorConfig, session: requests.Session | None = None,
                 sleep: Callable[[float], None] = time.sleep,
                 rng: random.Random | None = None):
        if not (config.bearer_token or (config.username and config.password)):
            raise EpicorError("Set either a bearer token or a user name and password.")
        self.config = config
        self.session = session or requests.Session()
        self.session.headers.update({"X-API-Key": config.api_key, "Accept": "application/json"})
        if config.bearer_token:
            self.session.headers["Authorization"] = f"Bearer {config.bearer_token}"
        else:
            self.session.auth = (config.username or "", config.password or "")
        self.session.verify = config.verify_tls
        self.stats = ClientStats()
        self._sleep = sleep
        self._rng = rng or random.Random()

    # -- URLs --
    @property
    def odata_root(self) -> str:
        return f"{self.config.base_url.rstrip('/')}/api/v2/odata/{quote(self.config.company)}"

    def entity_set_url(self, service: str, entity_set: str) -> str:
        return f"{self.odata_root}/{service}/{entity_set}"

    def baq_url(self, baq_id: str) -> str:
        return f"{self.odata_root}/BaqSvc/{quote(baq_id)}/Data"

    # -- public reads --
    def get_entity_set(self, service: str, entity_set: str, *, select: Sequence[str] | None = None,
                       filter: str | None = None, orderby: Sequence[str] | None = None,
                       page_size: int | None = None) -> Iterator[Row]:
        """Yield every row of a business-object entity set, e.g.
        ``("Erp.BO.JobEntrySvc", "JobEntries")``."""
        yield from self._paged(self.entity_set_url(service, entity_set), select, filter,
                               orderby, page_size)

    def get_baq(self, baq_id: str, *, select: Sequence[str] | None = None,
                filter: str | None = None, orderby: Sequence[str] | None = None,
                parameters: Mapping[str, Any] | None = None,
                page_size: int | None = None) -> Iterator[Row]:
        """Yield every row of a BAQ. ``parameters`` become BAQ parameters on the query string."""
        yield from self._paged(self.baq_url(baq_id), select, filter, orderby, page_size,
                               extra=parameters)

    def count(self, url: str, filter: str | None = None) -> int:
        params = {"$top": "0", "$count": "true"}
        if filter:
            params["$filter"] = filter
        body = self._get_json(url, params)
        return int(body.get("@odata.count", 0))

    # -- paging --
    def _paged(self, url: str, select: Sequence[str] | None, filter: str | None,
               orderby: Sequence[str] | None, page_size: int | None,
               extra: Mapping[str, Any] | None = None, max_pages: int = 100_000) -> Iterator[Row]:
        size = page_size or self.config.page_size
        base: dict[str, str] = {}
        if select:
            base["$select"] = ",".join(select)
        if filter:
            base["$filter"] = filter
        if orderby:
            base["$orderby"] = ",".join(orderby)
        for k, v in (extra or {}).items():
            base[k] = str(v)

        skip, pages = 0, 0
        while True:
            # One window of `size` rows: ask with $top/$skip, then follow any
            # nextLinks the server adds inside that window.
            params = dict(base, **{"$top": str(size), "$skip": str(skip)})
            body = self._get_json(url, params)
            window_rows, seen_links = 0, set()
            while True:
                pages += 1
                if pages > max_pages:
                    raise EpicorError(f"Stopped after {max_pages} pages from {url}")
                rows = body.get("value", [])
                self.stats.pages += 1
                self.stats.rows += len(rows)
                window_rows += len(rows)
                yield from rows
                next_link = body.get("@odata.nextLink")
                if not next_link:
                    break
                if next_link in seen_links:
                    raise EpicorError(f"Server repeated a nextLink: {next_link}")
                seen_links.add(next_link)
                body = self._get_json(urljoin(url, next_link), None)
            if window_rows < size:
                return
            skip += size

    # -- HTTP with retries --
    def _get_json(self, url: str, params: Mapping[str, str] | None) -> dict[str, Any]:
        cfg = self.config
        attempt = 0
        while True:
            self.stats.requests += 1
            try:
                resp = self.session.get(url, params=params, timeout=cfg.timeout)
            except (requests.ConnectionError, requests.Timeout) as exc:
                if attempt >= cfg.max_retries:
                    raise EpicorRetryError(f"{url}: gave up after {attempt + 1} tries ({exc})") from exc
                delay = self._backoff(attempt, None)
                log.warning("Connection problem on %s, retry %d in %.2fs", url, attempt + 1, delay)
            else:
                if resp.status_code == 200:
                    return resp.json()
                message = _error_message(resp)
                if resp.status_code in (401, 403):
                    raise EpicorAuthError(resp.status_code, message, url)
                if resp.status_code not in RETRYABLE_STATUS:
                    raise EpicorHTTPError(resp.status_code, message, url)
                if attempt >= cfg.max_retries:
                    raise EpicorRetryError(
                        f"{url}: HTTP {resp.status_code} after {attempt + 1} tries ({message})")
                delay = self._backoff(attempt, resp.headers.get("Retry-After"))
                log.warning("HTTP %s on %s, retry %d in %.2fs", resp.status_code, url,
                            attempt + 1, delay)
            self.stats.retries += 1
            attempt += 1
            self._sleep(delay)

    def _backoff(self, attempt: int, retry_after: str | None) -> float:
        cfg = self.config
        if retry_after:
            seconds = _parse_retry_after(retry_after)
            if seconds is not None:
                return min(max(seconds, 0.0), cfg.backoff_max)
        exp = min(cfg.backoff_max, cfg.backoff_base * (2 ** attempt))
        return exp * self._rng.uniform(0.5, 1.0)


def _parse_retry_after(value: str) -> float | None:
    try:
        return float(value)
    except ValueError:
        pass
    try:
        when = parsedate_to_datetime(value)
    except (TypeError, ValueError):
        return None
    return (when - datetime.now(when.tzinfo)).total_seconds()


def _error_message(resp: requests.Response) -> str:
    try:
        body = resp.json()
    except ValueError:
        return resp.text[:200]
    err = body.get("error") if isinstance(body, dict) else None
    if isinstance(err, dict):
        return str(err.get("message") or err)
    return str(body)[:200]
