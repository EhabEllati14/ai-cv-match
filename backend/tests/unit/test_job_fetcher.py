"""T07: SSRF-safe job URL fetcher (SSRF-01…SSRF-12, JOB-02, JOB-07, JOB-08).

A local aiohttp server plays the job site. A fake resolver maps test host names to it, and a test
policy allows only that server's loopback address and port, so the real policy stays strict and
no test touches the network.
"""

import asyncio
import ipaddress
import time
from collections.abc import AsyncIterator, Awaitable, Callable
from dataclasses import dataclass, field

import pytest
from aiohttp import web
from aiohttp.test_utils import TestServer

from app.core.errors import AppError
from app.services.jobs import (
    DEFAULT_POLICY,
    FetchPolicy,
    check_url,
    fetch_job_text,
    is_public_ip,
    validate_job_url,
)
from app.services.jobs.fetcher import LOGIN_WALL_MAX_CHARS, USER_AGENT, extract_job_text
from app.services.jobs.url_policy import IPAddress, parse_ipv4_loose, system_resolve
from tests.fixtures import jobs

HOST = "jobs.example.test"
LOOPBACK = ipaddress.ip_address("127.0.0.1")
Handler = Callable[[web.Request], Awaitable[web.StreamResponse]]


@dataclass
class FakeDns:
    """Answers from a table, records every lookup, can change answers between lookups."""

    table: dict[str, list[list[str]]] = field(default_factory=dict)
    calls: list[str] = field(default_factory=list)

    async def __call__(self, host: str, port: int) -> list[str]:
        self.calls.append(host)
        answers = self.table.get(host)
        if not answers:
            raise OSError("NXDOMAIN")
        return answers.pop(0) if len(answers) > 1 else answers[0]


async def no_dns(host: str, port: int) -> list[str]:
    raise AssertionError(f"DNS must not be used for {host}")


@dataclass
class Site:
    server: TestServer
    seen: list[web.Request]

    @property
    def port(self) -> int:
        assert self.server.port is not None
        return self.server.port

    def url(self, path: str, host: str = HOST) -> str:
        return f"http://{host}:{self.port}{path}"

    def policy(self, **overrides: float | int) -> FetchPolicy:
        def allowed(ip: IPAddress) -> bool:
            return ip == LOOPBACK

        return FetchPolicy(allowed_ports=frozenset({self.port}), is_allowed_ip=allowed, **overrides)  # type: ignore[arg-type]


def _html(text: str, status: int = 200) -> web.Response:
    return web.Response(text=text, content_type="text/html", status=status)


@pytest.fixture
async def site() -> AsyncIterator[Site]:
    seen: list[web.Request] = []

    @web.middleware
    async def record(request: web.Request, handler: Handler) -> web.StreamResponse:
        seen.append(request)
        return await handler(request)

    async def slow(request: web.Request) -> web.StreamResponse:
        resp = web.StreamResponse(headers={"Content-Type": "text/html"})
        await resp.prepare(request)
        for _ in range(60):
            await resp.write(b"a")
            await asyncio.sleep(1)
        return resp

    async def big(request: web.Request) -> web.StreamResponse:
        resp = web.StreamResponse(headers={"Content-Type": "text/html"})
        await resp.prepare(request)
        await resp.write(jobs.job_page().encode())
        filler = b"<!-- " + b"x" * (64 * 1024) + b" -->"
        for _ in range(48):  # ~3 MB in total
            await resp.write(filler)
        return resp

    async def big_empty(request: web.Request) -> web.StreamResponse:
        resp = web.StreamResponse(headers={"Content-Type": "text/html"})
        await resp.prepare(request)
        for _ in range(48):
            await resp.write(b"<div>" + b" " * (64 * 1024) + b"</div>")
        return resp

    def redirect(to: str) -> web.Response:
        return web.Response(status=302, headers={"Location": to})

    def reply(make: Callable[[web.Request], web.StreamResponse]) -> Handler:
        async def handler(request: web.Request) -> web.StreamResponse:
            return make(request)

        return handler

    def hop(request: web.Request) -> web.StreamResponse:
        n = int(request.match_info["n"])
        return redirect(f"/hop/{n - 1}" if n > 1 else "/job")

    routes: dict[str, Handler] = {
        "/job": reply(lambda _: _html(jobs.job_page())),
        "/plain": reply(
            lambda _: web.Response(text=jobs.JOB_AI_ENGINEER, content_type="text/plain", charset="utf-8")
        ),
        "/login": reply(lambda _: _html(jobs.LOGIN_WALL_PAGE)),
        "/js": reply(lambda _: _html(jobs.JS_ONLY_PAGE)),
        "/pdf": reply(lambda _: web.Response(body=b"%PDF-1.7", content_type="application/pdf")),
        "/missing": reply(lambda _: _html(jobs.job_page(), status=404)),
        "/forbidden": reply(lambda _: _html(jobs.job_page(), status=403)),
        "/no-location": reply(lambda _: web.Response(status=302)),
        "/cookie": reply(
            lambda _: web.Response(
                status=302, headers={"Location": "/echo-cookie", "Set-Cookie": "sid=secret"}
            )
        ),
        "/echo-cookie": reply(
            lambda r: _html(jobs.job_page(r.headers.get("Cookie", "") + jobs.JOB_AI_ENGINEER))
        ),
        "/hop/{n}": reply(hop),
        "/to": reply(lambda r: redirect(r.query["u"])),
        "/slow": slow,
        "/big": big,
        "/big-empty": big_empty,
    }
    app = web.Application(middlewares=[record])
    for path, handler in routes.items():
        app.router.add_get(path, handler)
    server = TestServer(app, host="127.0.0.1")
    await server.start_server()
    try:
        yield Site(server, seen)
    finally:
        await server.close()


def _dns(_site: Site) -> FakeDns:
    return FakeDns({HOST: [["127.0.0.1"]]})


async def _blocked(url: str, resolver: object = no_dns, policy: FetchPolicy = DEFAULT_POLICY) -> None:
    with pytest.raises(AppError) as exc:
        await validate_job_url(url, resolver=resolver, policy=policy)  # type: ignore[arg-type]
    assert (exc.value.status, exc.value.code) == (422, "JOB_URL_BLOCKED")


async def _fetch_error(site: Site, path: str, resolver: FakeDns | None = None, **policy: float | int) -> str:
    with pytest.raises(AppError) as exc:
        await fetch_job_text(site.url(path), resolver=resolver or _dns(site), policy=site.policy(**policy))
    assert exc.value.status == 422
    return exc.value.code


# ---------------------------------------------------------------- policy (no connection at all)


@pytest.mark.parametrize(
    "url",
    [
        "http://127.0.0.1:8000/health",
        "http://localhost/",
        "http://127.0.0.1/",
        "http://LOCALHOST./",
        "http://api.localhost/",
        "http://[::1]/",
    ],
)
async def test_ssrf_01_loopback_blocked_without_connecting(url: str) -> None:
    await _blocked(url)  # `no_dns` fails the test if a lookup (or connection) is attempted


async def test_ssrf_02_cloud_metadata_blocked() -> None:
    await _blocked("http://169.254.169.254/latest/meta-data/")
    await _blocked("http://[fd00:ec2::254]/latest/meta-data/")


@pytest.mark.parametrize(
    "host",
    [
        "10.0.0.1",
        "172.16.0.1",
        "192.168.1.1",
        "100.64.0.1",
        "[fc00::1]",
        "[fe80::1]",
        "0.0.0.0",  # noqa: S104 - an address under test, not a bind
        "224.0.0.1",
        "240.0.0.1",
        "255.255.255.255",
        "[::]",
        "[ff02::1]",
        "198.18.0.1",
        "192.0.2.10",
    ],
)
async def test_ssrf_03_private_and_special_ranges_blocked(host: str) -> None:
    await _blocked(f"http://{host}/")


@pytest.mark.parametrize(
    "host",
    [
        "2130706433",
        "0x7f.0.0.1",
        "017700000001",
        "[::ffff:127.0.0.1]",
        "0x7f000001",
        "127.1",
        "0177.0.0.1",
        "[::ffff:7f00:1]",
        "[2002:7f00:1::]",
        "[64:ff9b::a9fe:a9fe]",
        "[2001::1]",
        "169.254.43518",
    ],
)
async def test_ssrf_04_alternative_ip_encodings_blocked(host: str) -> None:
    await _blocked(f"http://{host}/")


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("2130706433", "127.0.0.1"),
        ("0x7f.0.0.1", "127.0.0.1"),
        ("017700000001", "127.0.0.1"),
        ("127.1", "127.0.0.1"),
        ("8.8.8.8", "8.8.8.8"),
        ("1.2.3", "1.2.0.3"),
    ],
)
def test_ssrf_04_canonical_ipv4_parsing(raw: str, expected: str) -> None:
    assert str(parse_ipv4_loose(raw)) == expected


@pytest.mark.parametrize(
    "host", ["1.2.3.4.5", "256.0.0.1", "0x100.0.0.1", "09.1.1.1", "example.123", "4294967296"]
)
async def test_numeric_looking_but_invalid_hosts_blocked(host: str) -> None:
    await _blocked(f"http://{host}/")


async def test_ssrf_05_dns_name_resolving_to_private_ip_blocked() -> None:
    await _blocked(f"http://{HOST}/job", resolver=FakeDns({HOST: [["10.1.2.3"]]}))


async def test_ssrf_05_any_private_address_in_answer_blocks() -> None:
    await _blocked(f"http://{HOST}/job", resolver=FakeDns({HOST: [["8.8.8.8", "192.168.0.5"]]}))


@pytest.mark.parametrize(
    "url",
    [
        "file:///etc/passwd",
        "ftp://x.example.com/",
        "gopher://x.example.com/",
        "http://example.com:6379/",
        "http://example.com:8080/",
        "javascript:alert(1)",
        "data:text/html,hi",
        "//example.com/",
        "example.com/job",
        "http:///nohost",
        "http://example.com:99999/",
        "http://exa mple.com/",
        "http://example.com\\@evil/",
        "http://intranet/",
        "http://-bad-.example.com/",
    ],
)
async def test_ssrf_09_forbidden_schemes_ports_and_forms_blocked(url: str) -> None:
    await _blocked(url)


@pytest.mark.parametrize(
    "url",
    ["https://user:pass@example.com/job", "https://user@example.com/job", "https://:pass@example.com/job"],
)
async def test_ssrf_10_credentials_in_url_blocked(url: str) -> None:
    await _blocked(url)


def test_url_length_limit() -> None:
    ok = "https://jobs.example.com/" + "a" * (2048 - len("https://jobs.example.com/"))
    assert check_url(ok).url == ok
    with pytest.raises(AppError):
        check_url(ok + "a")


def test_check_url_canonical_form() -> None:
    target = check_url("HTTPS://Jobs.Example.COM./path?q=1#frag")
    assert (target.url, target.ip_literal) == ("https://jobs.example.com/path?q=1", None)
    assert check_url("http://bücher.example/x").host == "xn--bcher-kva.example"
    assert check_url("http://example.com:443/").port == 443


@pytest.mark.parametrize("ip", ["8.8.8.8", "1.1.1.1", "2606:4700:4700::1111", "::ffff:8.8.8.8"])
def test_public_addresses_allowed(ip: str) -> None:
    assert is_public_ip(ipaddress.ip_address(ip))


async def test_public_name_passes_request_time_check() -> None:
    dns = FakeDns({"jobs.example.com": [["93.184.215.14"]]})
    await validate_job_url("https://jobs.example.com/ai", resolver=dns)
    assert dns.calls == ["jobs.example.com"]


async def test_unresolvable_name_is_unreadable_not_blocked() -> None:
    with pytest.raises(AppError) as exc:
        await validate_job_url("https://nothing.example.com/", resolver=FakeDns())
    assert exc.value.code == "JOB_URL_UNREADABLE"


def test_default_policy_matches_spec() -> None:
    p = DEFAULT_POLICY
    assert (p.allowed_ports, p.max_redirects, p.connect_timeout_s, p.total_timeout_s) == (
        frozenset({80, 443}),
        3,
        5.0,
        10.0,
    )
    assert (p.max_bytes, p.max_chars, p.min_chars) == (2 * 1024 * 1024, 20_000, 300)
    assert not p.is_allowed_ip(LOOPBACK)


# ---------------------------------------------------------------- fetching (local test server)


async def test_job_02_public_job_page_main_text_extracted(site: Site) -> None:
    fetched = await fetch_job_text(site.url("/job"), resolver=_dns(site), policy=site.policy())
    assert "Build and maintain Python services (FastAPI)" in fetched.text
    assert "Experience with LangGraph" in fetched.text
    for noise in ("NAV-FOOTER-MARKER", "Cookie settings", "TRACKING-SCRIPT-TEXT", "About us"):
        assert noise not in fetched.text
    assert fetched.final_url == site.url("/job")
    assert not fetched.truncated
    request = site.seen[-1]
    assert request.headers["User-Agent"] == USER_AGENT
    assert (
        request.host == f"{HOST}:{site.port}"
    )  # original Host header kept while connecting to the pinned IP
    assert "Cookie" not in request.headers and "Authorization" not in request.headers


async def test_plain_text_job_page(site: Site) -> None:
    fetched = await fetch_job_text(site.url("/plain"), resolver=_dns(site), policy=site.policy())
    assert fetched.text == jobs.JOB_AI_ENGINEER.strip()


async def test_job_07_login_wall_unreadable(site: Site) -> None:
    assert await _fetch_error(site, "/login") == "JOB_URL_UNREADABLE"


async def test_job_08_javascript_only_page_unreadable(site: Site) -> None:
    assert await _fetch_error(site, "/js") == "JOB_URL_UNREADABLE"


@pytest.mark.parametrize("path", ["/pdf", "/missing", "/forbidden", "/no-location"])
async def test_non_html_error_status_or_broken_redirect_unreadable(site: Site, path: str) -> None:
    assert await _fetch_error(site, path) == "JOB_URL_UNREADABLE"


async def test_ssrf_06_dns_rebinding_single_lookup_pinned(site: Site) -> None:
    dns = FakeDns({HOST: [["127.0.0.1"], ["10.6.6.6"]]})  # second answer would be the attack
    fetched = await fetch_job_text(site.url("/job"), resolver=dns, policy=site.policy())
    assert dns.calls == [HOST]  # exactly one lookup; the connection used the validated address
    assert "FastAPI" in fetched.text


async def test_ssrf_06_rebinding_on_redirect_hop_is_revalidated(site: Site) -> None:
    dns = FakeDns({HOST: [["127.0.0.1"]], "evil.example.test": [["10.1.2.3"]]})
    target = site.url("/job", host="evil.example.test")
    assert await _fetch_error(site, f"/to?u={target}", resolver=dns) == "JOB_URL_BLOCKED"
    assert dns.calls == [HOST, "evil.example.test"]


@pytest.mark.parametrize(
    "target",
    [
        "http://127.0.0.1/",
        "http://169.254.169.254/latest/meta-data/",
        "http://10.0.0.1:{port}/",
        "file:///etc/passwd",
        "http://user:pw@" + HOST + ":{port}/job",
    ],
)
async def test_ssrf_07_redirect_to_internal_address_blocked(site: Site, target: str) -> None:
    url = target.format(port=site.port)
    assert await _fetch_error(site, f"/to?u={url}") == "JOB_URL_BLOCKED"
    assert [r.path for r in site.seen] == ["/to"]  # the forbidden target was never requested


async def test_redirects_up_to_three_hops_followed(site: Site) -> None:
    fetched = await fetch_job_text(site.url("/hop/3"), resolver=_dns(site), policy=site.policy())
    assert fetched.final_url == site.url("/job")
    assert [r.path for r in site.seen] == ["/hop/3", "/hop/2", "/hop/1", "/job"]


async def test_ssrf_08_too_many_redirects_unreadable(site: Site) -> None:
    assert await _fetch_error(site, "/hop/5") == "JOB_URL_UNREADABLE"
    assert len(site.seen) == 4  # first request + 3 followed hops, then stop


async def test_cookies_from_redirects_are_not_sent(site: Site) -> None:
    fetched = await fetch_job_text(site.url("/cookie"), resolver=_dns(site), policy=site.policy())
    assert "sid=secret" not in fetched.text
    assert "Cookie" not in site.seen[-1].headers


async def test_ssrf_11_oversized_response_truncated_at_cap(site: Site) -> None:
    fetched = await fetch_job_text(site.url("/big"), resolver=_dns(site), policy=site.policy())
    assert fetched.truncated
    assert "Build and maintain Python services" in fetched.text


async def test_ssrf_11_oversized_response_without_text_unreadable(site: Site) -> None:
    assert await _fetch_error(site, "/big-empty") == "JOB_URL_UNREADABLE"


async def test_ssrf_12_slow_server_aborted_at_total_timeout(site: Site) -> None:
    start = time.monotonic()
    assert await _fetch_error(site, "/slow", total_timeout_s=1.5) == "JOB_URL_UNREADABLE"
    assert time.monotonic() - start < 4  # aborted by the total budget, not by the server finishing


async def test_connection_refused_unreadable(site: Site) -> None:
    policy = FetchPolicy(allowed_ports=frozenset({1}), is_allowed_ip=lambda ip: ip == LOOPBACK)
    with pytest.raises(AppError) as exc:
        await fetch_job_text(f"http://{HOST}:1/job", resolver=_dns(site), policy=policy)
    assert exc.value.code == "JOB_URL_UNREADABLE"


# ---------------------------------------------------------------- extraction


def test_extraction_truncates_to_max_chars() -> None:
    long_job = (jobs.JOB_AI_ENGINEER + "\n") * 12
    text = extract_job_text(jobs.job_page(long_job).encode(), "text/html", "utf-8")
    assert 19_000 < len(text) <= 20_000


def test_extraction_unknown_charset_falls_back_to_utf8() -> None:
    text = extract_job_text(jobs.JOB_AI_ENGINEER.encode(), "text/plain", "x-unknown-charset")
    assert text.startswith("AI Engineer")


def test_extraction_arabic_page() -> None:
    arabic = "\n".join(
        ["مهندس ذكاء اصطناعي - المتطلبات"] + ["خبرة ثلاث سنوات في بايثون وقواعد البيانات."] * 12
    )
    text = extract_job_text(jobs.job_page(arabic).encode(), "text/html", "utf-8")
    assert "خبرة ثلاث سنوات في بايثون" in text


def test_long_page_with_password_field_is_not_a_login_wall() -> None:
    page = jobs.job_page(jobs.JOB_AI_ENGINEER).replace("</main>", '<input type="password"></main>')
    assert len(extract_job_text(page.encode(), "text/html", "utf-8")) >= LOGIN_WALL_MAX_CHARS


async def test_system_resolver_returns_unique_addresses() -> None:
    addresses = await system_resolve("localhost", 80)
    assert addresses and len(addresses) == len(set(addresses))
    assert {"127.0.0.1", "::1"} & set(addresses)
