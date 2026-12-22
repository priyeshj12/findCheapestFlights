"""POST with retries, shared by Google Flights and Discord, and a way to do several at once."""

import logging
import random
from collections.abc import Callable, Iterable
from concurrent.futures import ThreadPoolExecutor
from threading import Event
from typing import Any, TypeVar
from urllib.parse import urlsplit

import requests

from .proxies import Proxies

log = logging.getLogger(__name__)
T = TypeVar("T")
Item = TypeVar("Item")

# Google needs up to 30 seconds for prices it has to work out, while parsing takes 2 milliseconds.
# So the time goes into waiting, and threads wait as well as asyncio does. More workers than this
# mostly earn more refusals.
WORKERS = 4
ATTEMPTS = 6
FIRST_WAIT = 0.5  # Most of Google's errors are instant and random, so the first retry is quick.
RATE_LIMIT_WAIT = 8.0  # After a 429 that does not say how long to wait.
MAX_WAIT = 60.0
TIMEOUT = (5, 45)  # Google can take 20+ seconds on dates it has not priced recently.


class RequestFailed(Exception):
    """The request did not work and repeating it as is will not help."""


class Transient(RequestFailed):
    """The request did not work, but the same request may work in a moment."""

    def __init__(
        self, reason: str, retry_after: float | None = None, unwelcome: bool = False
    ) -> None:
        super().__init__(reason)
        self.retry_after = retry_after
        self.unwelcome = unwelcome  # Tied to where the request came from, so a proxy can help.


class Throttled(Exception):
    """The service keeps refusing, so the whole scan should stop until the next round.

    Not a RequestFailed on purpose: those are handled one by one, and the scan goes on.
    """


def post(
    session: requests.Session,
    url: str,
    read: Callable[[requests.Response], T],
    proxies: Proxies | None = None,
    halt: Event | None = None,
    **kwargs: Any,
) -> T:
    """POST and return `read(response)`, retrying whenever either step raises Transient.

    With `proxies`, every attempt goes through the next one in the list. Setting `halt` ends the
    waiting and retrying in every thread that shares it.
    """
    halt = halt or Event()
    attempt = 1
    while True:
        proxy = proxies.take() if proxies else None
        if proxy:
            kwargs["proxies"] = {"https": proxy}
        try:
            return read(_send(session, url, **kwargs))
        except Transient as error:
            wait = error.retry_after
            if proxies and proxy and error.unwelcome:
                proxies.rest(proxy)
                wait = None  # The next proxy does not have to sit out this one's penalty.
            if wait is None:
                wait = FIRST_WAIT * 2 ** (attempt - 1) * random.uniform(0.5, 1)
            if attempt == ATTEMPTS or wait > MAX_WAIT:
                raise
            log.warning("%s, retrying in %.1fs (%d/%d)", error, wait, attempt, ATTEMPTS)
            # Google's failures stick to a connection, so the next attempt gets a new one.
            session.close()
            if halt.wait(wait):
                raise
        attempt += 1


def in_parallel(work: Callable[[Item], T], items: Iterable[Item]) -> list[T]:
    """The results in the order of `items`. A worker that waits to retry keeps its place, so the
    pressure on the other side drops by itself when it starts refusing."""
    pool = ThreadPoolExecutor(WORKERS)
    try:
        return list(pool.map(work, items))
    finally:
        pool.shutdown(wait=False, cancel_futures=True)  # Ctrl+C should not finish the queue.


def _send(session: requests.Session, url: str, **kwargs: Any) -> requests.Response:
    # Errors name the host but never the full URL: webhooks and proxies hold credentials.
    host = urlsplit(url).hostname
    try:
        response = session.post(url, timeout=TIMEOUT, **kwargs)
    except requests.RequestException as error:
        raise Transient(f"{host}: {type(error).__name__}", unwelcome=True) from None
    if response.status_code == 429:
        wait = _retry_after(response) or RATE_LIMIT_WAIT
        raise Transient(f"{host}: HTTP 429", wait, unwelcome=True)
    if response.status_code >= 500:
        raise Transient(f"{host}: HTTP {response.status_code}", _retry_after(response))
    if not response.ok:
        raise RequestFailed(f"{host}: HTTP {response.status_code}")
    return response


def _retry_after(response: requests.Response) -> float | None:
    try:
        return max(0.0, float(response.headers["Retry-After"]))
    except (KeyError, ValueError):
        return None
