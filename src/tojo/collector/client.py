from dataclasses import dataclass, field
from datetime import UTC, datetime
from email.utils import parsedate_to_datetime
from time import monotonic

import httpx

from .schemas import RAILWAY


def date(value):
    try:
        parsed = parsedate_to_datetime(value)
        return parsed if parsed.tzinfo else None
    except (ValueError, TypeError, OverflowError, IndexError):
        return None


def integer(value):
    if value and value.isascii() and value.isdecimal() and len(value) <= 9:
        return int(value)


@dataclass
class Result:
    outcome: str
    finished: datetime
    elapsed_ms: int
    status: int | None = None
    http_date: datetime | None = None
    remaining: tuple = (None, None, None)
    retry_after: float = 0
    payload: list = field(default_factory=list, repr=False)


def fetch(client, endpoint, key):
    start = monotonic()
    try:
        response = client.get(
            "https://api-challenge.odpt.org/api/v4/odpt:" + endpoint,
            params={"odpt:railway": RAILWAY, "acl:consumerKey": key},
        )
    except httpx.RequestError as exc:
        outcome = "timeout" if isinstance(exc, httpx.TimeoutException) else "network_error"
        return Result(outcome, datetime.now(UTC), round((monotonic() - start) * 1000))
    now = datetime.now(UTC)
    headers = response.headers
    retry = headers.get("retry-after")
    until = date(retry)
    result = Result(
        "http_error",
        now,
        round((monotonic() - start) * 1000),
        response.status_code,
        date(headers.get("date")),
        tuple(
            integer(headers.get("x-ratelimit-remaining-" + unit))
            for unit in ("minute", "hour", "day")
        ),
        (until - now).total_seconds() if until else integer(retry) or 0,
    )
    if response.is_success:
        result.outcome = "invalid"
        try:
            data = response.json()
        except (ValueError, RecursionError):
            return result
        if isinstance(data, list) and all(isinstance(row, dict) for row in data):
            result.outcome = "ok" if data else "empty"
            result.payload = data
    return result
