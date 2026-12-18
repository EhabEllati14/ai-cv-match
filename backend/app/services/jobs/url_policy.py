"""Job URL policy (spec 07 §3 steps 1-2): which URLs and addresses the fetcher may contact.

Pure functions plus one DNS lookup per hop. Anything the policy refuses raises `JobUrlBlocked`;
anything that is allowed but cannot be resolved raises `JobUrlUnreadable`.
"""

import asyncio
import ipaddress
import re
import socket
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from urllib.parse import urlsplit

from app.core.errors import JobUrlBlocked, JobUrlUnreadable

IPAddress = ipaddress.IPv4Address | ipaddress.IPv6Address
HostResolver = Callable[[str, int], Awaitable[list[str]]]

MAX_URL_LENGTH = 2048
_DEFAULT_PORTS = {"http": 80, "https": 443}
# Characters that browsers and URL parsers disagree on; a job link never needs them.
_UNSAFE_CHARS = re.compile(r"[\x00-\x20\x7f\\]")
_NUMERIC_LABEL = re.compile(r"^(?:0x[0-9a-f]*|[0-9]+)$", re.IGNORECASE)
_HOST_LABEL = re.compile(r"^(?!-)[a-z0-9_-]{1,63}(?<!-)$")
_LOCAL_NAMES = ("localhost", "localhost.localdomain", "ip6-localhost", "ip6-loopback")
_OCTET_MAX = 0xFF
_NAT64 = (ipaddress.ip_network("64:ff9b::/96"), ipaddress.ip_network("64:ff9b:1::/48"))


def is_public_ip(ip: IPAddress) -> bool:
    """True only for globally routable unicast addresses, looking through IPv6 wrappers of IPv4."""
    if isinstance(ip, ipaddress.IPv6Address):
        if ip.ipv4_mapped is not None:
            return is_public_ip(ip.ipv4_mapped)
        if ip.sixtofour is not None:
            return is_public_ip(ip.sixtofour)
        if ip.teredo is not None:
            return False
        if any(ip in net for net in _NAT64):
            return is_public_ip(ipaddress.IPv4Address(int(ip) & 0xFFFFFFFF))
        if ip.is_site_local:
            return False
    return ip.is_global and not (
        ip.is_private
        or ip.is_loopback
        or ip.is_link_local
        or ip.is_multicast
        or ip.is_reserved
        or ip.is_unspecified
    )


@dataclass(frozen=True)
class FetchPolicy:
    """Limits from spec 07 §3. Tests may narrow or point them at a local server."""

    allowed_ports: frozenset[int] = frozenset({80, 443})
    is_allowed_ip: Callable[[IPAddress], bool] = field(default=is_public_ip)
    max_redirects: int = 3
    connect_timeout_s: float = 5.0
    total_timeout_s: float = 10.0
    max_bytes: int = 2 * 1024 * 1024
    max_chars: int = 20_000
    min_chars: int = 300


DEFAULT_POLICY = FetchPolicy()


@dataclass(frozen=True)
class UrlTarget:
    """A URL that passed the static checks, in canonical form."""

    scheme: str
    host: str  # IDNA-encoded lower-case name, or the canonical IP text
    port: int
    path_query: str
    ip_literal: IPAddress | None

    @property
    def url(self) -> str:
        host = f"[{self.host}]" if ":" in self.host else self.host
        default = _DEFAULT_PORTS[self.scheme] == self.port
        return f"{self.scheme}://{host}{'' if default else f':{self.port}'}{self.path_query}"


def parse_ipv4_loose(host: str) -> ipaddress.IPv4Address | None:
    """Parse IPv4 the way `inet_aton` and browsers do: 1-4 parts, decimal, octal (0…) or hex (0x…).

    Returns None when `host` is not numeric. Raises `JobUrlBlocked` when it looks numeric but is
    malformed, because some resolver could still interpret it as an address.
    """
    parts = host.split(".")
    if not all(_NUMERIC_LABEL.match(p) for p in parts):
        if _NUMERIC_LABEL.match(parts[-1]):  # WHATWG: a numeric last label must be an IPv4 address
            raise JobUrlBlocked
        return None
    if len(parts) > 4:  # noqa: PLR2004 - IPv4 has at most 4 parts
        raise JobUrlBlocked
    try:
        values = [_ipv4_part(p) for p in parts]
    except ValueError:
        raise JobUrlBlocked from None
    *head, last = values
    if any(v > _OCTET_MAX for v in head) or last >= 256 ** (5 - len(values)):
        raise JobUrlBlocked
    number = last
    for i, v in enumerate(head):
        number += v << (8 * (3 - i))
    return ipaddress.IPv4Address(number)


def _ipv4_part(part: str) -> int:
    if part[:2].lower() == "0x":
        return int(part[2:] or "0", 16)
    if len(part) > 1 and part.startswith("0"):
        return int(part, 8)
    return int(part)


def check_url(url: str, policy: FetchPolicy = DEFAULT_POLICY) -> UrlTarget:
    """Static checks (spec 07 §3.1): scheme, credentials, port, length, host form, literal IPs."""
    if not url or len(url) > MAX_URL_LENGTH or _UNSAFE_CHARS.search(url):
        raise JobUrlBlocked
    try:
        parts = urlsplit(url)
        port = parts.port
    except ValueError:
        raise JobUrlBlocked from None
    scheme = parts.scheme.lower()
    if scheme not in _DEFAULT_PORTS or parts.username is not None or parts.password is not None:
        raise JobUrlBlocked
    if "@" in parts.netloc:
        raise JobUrlBlocked
    port = port if port is not None else _DEFAULT_PORTS[scheme]
    if port not in policy.allowed_ports:
        raise JobUrlBlocked
    host, ip = _canonical_host(parts.hostname or "")
    if ip is not None and not policy.is_allowed_ip(ip):
        raise JobUrlBlocked
    path_query = (parts.path or "/") + (f"?{parts.query}" if parts.query else "")
    return UrlTarget(scheme, host, port, path_query, ip)


def _canonical_host(raw: str) -> tuple[str, IPAddress | None]:
    host = raw.rstrip(".").lower()
    if not host:
        raise JobUrlBlocked
    if ":" in host:  # urlsplit already removed the brackets of an IPv6 literal
        try:
            ip6 = ipaddress.IPv6Address(host)
        except ValueError:
            raise JobUrlBlocked from None
        return str(ip6), ip6
    ip4 = parse_ipv4_loose(host)
    if ip4 is not None:
        return str(ip4), ip4
    try:
        ascii_host = host.encode("idna").decode("ascii")
    except UnicodeError:
        raise JobUrlBlocked from None
    labels = ascii_host.split(".")
    if not all(_HOST_LABEL.match(label) for label in labels) or len(ascii_host) > 253:  # noqa: PLR2004
        raise JobUrlBlocked
    if ascii_host in _LOCAL_NAMES or ascii_host.endswith(".localhost") or len(labels) < 2:  # noqa: PLR2004
        raise JobUrlBlocked  # single-label names resolve through local search domains
    return ascii_host, None


async def system_resolve(host: str, port: int) -> list[str]:
    """Default resolver: one `getaddrinfo` call, de-duplicated, order kept."""
    infos = await asyncio.get_running_loop().getaddrinfo(host, port, type=socket.SOCK_STREAM)
    return list(dict.fromkeys(str(info[4][0]) for info in infos))


async def resolve_target(
    target: UrlTarget, resolver: HostResolver = system_resolve, policy: FetchPolicy = DEFAULT_POLICY
) -> list[str]:
    """Resolve once (spec 07 §3.2) and refuse if **any** address is not allowed."""
    if target.ip_literal is not None:
        return [target.host]
    try:
        addresses = await resolver(target.host, target.port)
    except (OSError, UnicodeError):
        raise JobUrlUnreadable from None
    if not addresses:
        raise JobUrlUnreadable
    for address in addresses:
        try:
            ip = ipaddress.ip_address(address.split("%", 1)[0])
        except ValueError:
            raise JobUrlBlocked from None
        if not policy.is_allowed_ip(ip):
            raise JobUrlBlocked
    return addresses
