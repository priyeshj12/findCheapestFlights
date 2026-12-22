"""One POST with retries, shared by Google Flights and Discord."""

import logging
import random
import time
from collections.abc import Callable
from typing import Any, TypeVar
from urllib.parse import urlsplit

import requests

log = logging.getLogger(__name__)
T = TypeVar("T")

ATTEMPTS = 5
MAX_WAIT = 60.0
TIMEOUT = (5, 45)  # Google can take 20+ seconds on dates it has not priced recently.


class RequestFailed(Exception):
    """The request did not work and repeating it as is will not help."""


class Transient(RequestFailed):
    """The request did not work, but the same request may work in a moment."""

    def __init__(self, reason: str, retry_after: float | None = None) -> None:
        super().__init__(reason)
        self.retry_after = retry_after


class Throttled(Exception):
    """The service keeps refusing, so the whole scan should stop until the next round.

    Not a RequestFailed on purpose: those are handled one by one, and the scan goes on.
    """


def post(
    session: requests.Session, url: str, read: Callable[[requests.Response], T], **kwargs: Any
) -> T:
    """POST and return `read(response)`, retrying whenever either step raises Transient."""
    attempt = 1
    while True:
        try:
            return read(_send(session, url, **kwargs))
        except Transient as error:
            wait = error.retry_after
            if wait is None:
                wait = min(MAX_WAIT, 2.0**attempt) * random.uniform(0.5, 1)
            if attempt == ATTEMPTS or wait > MAX_WAIT:
                raise
            log.warning("%s, retrying in %.1fs (%d/%d)", error, wait, attempt, ATTEMPTS)
        # Google's failures stick to a connection, so the next attempt gets a new one.
        session.close()
        time.sleep(wait)
        attempt += 1


def _send(session: requests.Session, url: str, **kwargs: Any) -> requests.Response:
    # Errors name the host but never the full URL: a Discord webhook URL is a credential.
    host = urlsplit(url).hostname
    try:
        response = session.post(url, timeout=TIMEOUT, **kwargs)
    except requests.RequestException as error:
        raise Transient(f"{host}: {type(error).__name__}") from None
    if response.status_code == 429 or response.status_code >= 500:
        raise Transient(f"{host}: HTTP {response.status_code}", _retry_after(response))
    if not response.ok:
        raise RequestFailed(f"{host}: HTTP {response.status_code}")
    return response


def _retry_after(response: requests.Response) -> float | None:
    try:
        return max(0.0, float(response.headers["Retry-After"]))
    except (KeyError, ValueError):
        return None
