"""Outbound HTTP for discovery: SSRF guard, per-host pacing, robots.txt."""

import ipaddress
import logging
import re
import socket
import threading
import time
from functools import lru_cache
from urllib.parse import urljoin, urlsplit
from urllib.robotparser import RobotFileParser

import httpx

from .config import env
from .logs import log
from .queue import PermanentError, RetryLater

USER_AGENT = "APPLY-JobDiscovery/1.0 (self-hosted personal job search)"
MAX_BYTES = 30_000_000


class BlockedTarget(PermanentError):
    pass


@lru_cache(maxsize=2048)
def _resolve(host: str, _bucket: int) -> tuple[str, ...]:
    return tuple({info[4][0] for info in socket.getaddrinfo(host, None)})


def host_is_public(host: str) -> bool:
    if env().allow_private_targets:
        return True
    try:
        addrs = [host.strip("[]")] if _is_ip(host) else _resolve(host, int(time.time() // 60))
    except OSError:
        # Behind an HTTP proxy the container may have no DNS; the name itself is
        # then resolved by the proxy. Names that are obviously internal still fail.
        return "." in host and not host.endswith((".local", ".internal", ".lan", ".home", ".localhost"))
    return all(ipaddress.ip_address(a.split("%")[0]).is_global for a in addrs)


def _is_ip(host: str) -> bool:
    try:
        ipaddress.ip_address(host.strip("[]"))
        return True
    except ValueError:
        return False


def check_url(url: str) -> str:
    parts = urlsplit(url)
    if parts.scheme not in ("http", "https") or not parts.hostname or parts.username:
        raise BlockedTarget(f"not a usable web address: {url[:200]}")
    if not host_is_public(parts.hostname):
        raise BlockedTarget(f"{parts.hostname} is a private or local address")
    return url


class Fetcher:
    """One per discovery task. Paces requests per host across all threads."""

    _next: dict[str, float] = {}
    _lock = threading.Lock()

    def __init__(self, min_interval: float):
        self.min_interval = min_interval
        self._robots: dict[str, RobotFileParser] = {}
        self._client = httpx.Client(timeout=30, headers={"User-Agent": USER_AGENT}, follow_redirects=False)

    def __enter__(self):
        return self

    def __exit__(self, *_):
        self._client.close()

    def _pace(self, host: str) -> None:
        with self._lock:
            at = max(time.monotonic(), self._next.get(host, 0))
            self._next[host] = at + self.min_interval
        time.sleep(max(0, at - time.monotonic()))

    def request(self, method: str, url: str, **kw) -> httpx.Response:
        for _ in range(6):
            check_url(url)
            self._pace(urlsplit(url).hostname or "")
            try:
                r = self._client.request(method, url, **kw)
            except httpx.HTTPError as e:
                raise RetryLater(f"{urlsplit(url).hostname}: {type(e).__name__}") from e
            if r.is_redirect and re.search(r"maintenance-page|/outage\b", r.headers["location"]):
                raise RetryLater(f"{urlsplit(url).hostname} is down for maintenance", 3600)
            if r.is_redirect:
                url, method = urljoin(url, r.headers["location"]), "GET" if r.status_code == 303 else method
                continue
            if r.status_code == 429 or r.status_code >= 500:
                raw = r.headers.get("retry-after", "")
                raise RetryLater(
                    f"{urlsplit(url).hostname} answered {r.status_code}", float(raw) if raw.isdigit() else None
                )
            if r.status_code >= 400:
                raise PermanentError(f"{urlsplit(url).hostname} answered {r.status_code}")
            if len(r.content) > MAX_BYTES:
                raise PermanentError("response too large")
            return r
        raise PermanentError("too many redirects")

    def json(self, url: str, **kw):
        r = self.request(kw.pop("method", "GET"), url, **kw)
        try:
            return r.json()
        except ValueError as e:
            raise PermanentError(f"{urlsplit(url).hostname} did not return JSON") from e

    def allowed(self, url: str) -> bool:
        """robots.txt, for pages that are crawled rather than served as an API."""
        p = urlsplit(url)
        base = f"{p.scheme}://{p.netloc}"
        if base not in self._robots:
            rp = RobotFileParser()
            try:
                rp.parse(self.request("GET", base + "/robots.txt").text.splitlines())
            except PermanentError:
                rp.parse([])  # no robots.txt: nothing is disallowed
            except RetryLater:
                rp.disallow_all = True  # cannot tell, so do not crawl
                log(__name__, logging.WARNING, "robots.txt unavailable; not crawling", host=p.hostname)
            self._robots[base] = rp
        return self._robots[base].can_fetch(USER_AGENT, url)
