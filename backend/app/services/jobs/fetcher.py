"""SSRF-safe job page fetcher (spec 07 §3 steps 3-8, FR-2.2).

Each hop: static URL check → one DNS lookup → every address validated → connect only to those
addresses (pinned resolver; `Host` and TLS SNI/certificate still use the original name).
Redirects are followed by hand so every target goes through the same checks.
"""

import asyncio
import re
import socket
import warnings
from dataclasses import dataclass
from urllib.parse import urljoin

import aiohttp
from aiohttp.abc import AbstractResolver, ResolveResult

from app.core.errors import JobUrlUnreadable
from app.core.logging import get_logger
from app.services.jobs.text import normalize_job_text
from app.services.jobs.url_policy import (
    DEFAULT_POLICY,
    FetchPolicy,
    HostResolver,
    UrlTarget,
    check_url,
    resolve_target,
    system_resolve,
)

with warnings.catch_warnings():
    # trafilatura's own downloader imports urllib3's optional SOCKS support; we never use it.
    warnings.filterwarnings("ignore", message="SOCKS support in urllib3")
    import trafilatura

log = get_logger(__name__)

USER_AGENT = "Mozilla/5.0 (compatible; JobPageReader/1.0)"
_REDIRECTS = frozenset({301, 302, 303, 307, 308})
_ALLOWED_TYPES = frozenset({"text/html", "text/plain"})
_CHUNK = 64 * 1024
# A page with a password field and little readable text is a login wall (JOB-07).
LOGIN_WALL_MAX_CHARS = 1500
_PASSWORD_INPUT = re.compile(r"<input\b[^>]*\btype\s*=\s*[\"']?password", re.IGNORECASE)


@dataclass(frozen=True)
class FetchedJob:
    text: str
    final_url: str
    truncated: bool  # body hit the byte cap; text comes from the first `max_bytes`


class _PinnedResolver(AbstractResolver):
    """Answers only for the validated host, only with the validated addresses."""

    def __init__(self, host: str, addresses: list[str]) -> None:
        self._host = host
        self._addresses = addresses

    async def resolve(
        self, host: str, port: int = 0, family: socket.AddressFamily = socket.AF_INET
    ) -> list[ResolveResult]:
        if host != self._host:
            raise OSError("host is not the validated one")
        return [
            ResolveResult(
                hostname=host,
                host=address,
                port=port,
                family=socket.AF_INET6 if ":" in address else socket.AF_INET,
                proto=0,
                flags=socket.AI_NUMERICHOST,
            )
            for address in self._addresses
        ]

    async def close(self) -> None:
        return None


@dataclass(frozen=True)
class _Body:
    data: bytes
    mimetype: str
    charset: str | None
    truncated: bool


async def fetch_job_text(
    url: str, *, resolver: HostResolver = system_resolve, policy: FetchPolicy = DEFAULT_POLICY
) -> FetchedJob:
    """Fetch and extract the main text of a job page, or raise JOB_URL_BLOCKED / JOB_URL_UNREADABLE."""
    try:
        async with asyncio.timeout(policy.total_timeout_s):
            final_url, body = await _fetch(url, resolver, policy)
    except TimeoutError:
        log.info("job_url_unreadable", reason="timeout")
        raise JobUrlUnreadable from None
    text = await asyncio.to_thread(extract_job_text, body.data, body.mimetype, body.charset, policy)
    return FetchedJob(text=text, final_url=final_url, truncated=body.truncated)


async def validate_job_url(
    url: str, *, resolver: HostResolver = system_resolve, policy: FetchPolicy = DEFAULT_POLICY
) -> None:
    """Request-time check (422 JOB_URL_BLOCKED before any connection); the fetch re-checks."""
    await resolve_target(check_url(url, policy), resolver, policy)


async def _fetch(url: str, resolver: HostResolver, policy: FetchPolicy) -> tuple[str, _Body]:
    current = url
    for _hop in range(policy.max_redirects + 1):
        target = check_url(current, policy)
        addresses = await resolve_target(target, resolver, policy)
        location, body = await _request(target, addresses, policy)
        if body is not None:
            return target.url, body
        current = urljoin(target.url, location)
    log.info("job_url_unreadable", reason="too_many_redirects")
    raise JobUrlUnreadable


async def _request(target: UrlTarget, addresses: list[str], policy: FetchPolicy) -> tuple[str, _Body | None]:
    """One HTTP GET to the pinned addresses. Returns (redirect location, None) or ("", body)."""
    connector = aiohttp.TCPConnector(
        resolver=_PinnedResolver(target.host, addresses), use_dns_cache=False, force_close=True, limit=1
    )
    session = aiohttp.ClientSession(
        connector=connector,
        cookie_jar=aiohttp.DummyCookieJar(),
        trust_env=False,
        timeout=aiohttp.ClientTimeout(total=None, sock_connect=policy.connect_timeout_s),
        headers={"User-Agent": USER_AGENT, "Accept": "text/html,text/plain;q=0.9"},
    )
    try:
        async with (
            session,
            session.get(target.url, allow_redirects=False, max_line_size=16384, max_field_size=16384) as resp,
        ):
            if resp.status in _REDIRECTS:
                location = resp.headers.get("Location", "")
                if not location:
                    raise JobUrlUnreadable
                return location, None
            if not 200 <= resp.status < 300 or resp.content_type not in _ALLOWED_TYPES:  # noqa: PLR2004
                log.info("job_url_unreadable", reason="status_or_type", status=resp.status)
                raise JobUrlUnreadable
            data, truncated = await _read_capped(resp, policy.max_bytes)
            return "", _Body(data, resp.content_type, resp.charset, truncated)
    except aiohttp.ClientError:
        log.info("job_url_unreadable", reason="client_error")
        raise JobUrlUnreadable from None


async def _read_capped(resp: aiohttp.ClientResponse, max_bytes: int) -> tuple[bytes, bool]:
    buf = bytearray()
    async for chunk in resp.content.iter_chunked(_CHUNK):
        buf += chunk
        if len(buf) >= max_bytes:
            return bytes(buf[:max_bytes]), True
    return bytes(buf), False


def _decode(data: bytes, charset: str | None) -> str:
    try:
        return data.decode(charset or "utf-8", errors="replace")
    except LookupError:  # unknown charset name from the server
        return data.decode("utf-8", errors="replace")


def extract_job_text(
    data: bytes, mimetype: str, charset: str | None, policy: FetchPolicy = DEFAULT_POLICY
) -> str:
    """Main content only (no nav/footer/scripts), normalised and cut to `max_chars` (spec 07 §3.7)."""
    raw = _decode(data, charset)
    if mimetype == "text/plain":
        text = normalize_job_text(raw)
    else:
        extracted = trafilatura.extract(
            raw,
            output_format="txt",
            include_comments=False,
            include_tables=True,
            include_images=False,
            include_links=False,
            favor_recall=True,
            deduplicate=False,
        )
        text = normalize_job_text(extracted or "")
        if _PASSWORD_INPUT.search(raw) and len(text) < LOGIN_WALL_MAX_CHARS:
            log.info("job_url_unreadable", reason="login_wall")
            raise JobUrlUnreadable
    text = text[: policy.max_chars].rstrip()
    if len(text) < policy.min_chars:
        log.info("job_url_unreadable", reason="too_little_text")
        raise JobUrlUnreadable
    return text
