"""Phase 1: input validation, SSRF guard, fetching HTML with httpx (timeout, redirects, size cap).

SSRF (server-side request forgery): the user gives us a URL and our server fetches it. Without a
guard, someone could make the server fetch internal addresses it can reach but they can't, such
as 127.0.0.1, the private network or the cloud metadata service at 169.254.169.254.

The guard has four layers:
  1. Only http/https on ports 80/443, and no `user:pass@` in the URL.
  2. Resolve the hostname ourselves and reject it if ANY address it resolves to is not public.
  3. Connect to the exact IP we checked ("pinning"). Letting httpx resolve the name again would
     open a DNS-rebinding hole: a hostile DNS server could answer "public" to our check and
     "127.0.0.1" to the real connection. For HTTPS we still send the real hostname for SNI and
     certificate checks, so TLS verification is unchanged.
  4. Follow redirects by hand and run all of the above again on every hop, because a public
     page can redirect to an internal one.
"""

from __future__ import annotations

import codecs
import ipaddress
import re
import socket
import time
from dataclasses import dataclass, field
from typing import Callable
from urllib.parse import urljoin, urlsplit

import httpx

from core.errors import BlockedHost, FetchFailed, InvalidInput, PageTooLarge, UnreadablePage

USER_AGENT = "CiteReady-Audit/1.0"
TIMEOUT_S = 10.0  # whole fetch, all redirects included
MAX_REDIRECTS = 5
# Cap on *decoded* HTML (after gzip/brotli), so a small compressed download can't unpack into
# gigabytes. PRD said 2 MB; raised to 5 MB after razorpay.com (2.9 MB, 60% of it class/style
# attributes from a CSS framework) was refused. Parsing 2.9 MB takes about 2 s locally.
MAX_BYTES = 5 * 1024 * 1024
MAX_URL_LEN = 2048
QUERY_MIN, QUERY_MAX = 3, 200
ALLOWED_SCHEMES = {"http", "https"}
ALLOWED_PORTS = {80, 443}
HTML_TYPES = {"text/html", "application/xhtml+xml"}
REDIRECT_CODES = {301, 302, 303, 307, 308}

NAT64 = ipaddress.ip_network("64:ff9b::/96")

# resolver(host, port) -> list of IP strings. Swappable so tests never touch real DNS.
Resolver = Callable[[str, int], list[str]]


@dataclass
class FetchResult:
    requested_url: str
    final_url: str
    status_code: int
    content_type: str
    html: str
    size_bytes: int
    redirects: list[str] = field(default_factory=list)


# ---------------------------------------------------------------- input validation


def validate_input(url: str, query: str) -> tuple[str, str]:
    """Check the two user inputs (PRD §2). Returns them stripped, or raises InvalidInput (400)."""
    query = (query or "").strip()
    if not QUERY_MIN <= len(query) <= QUERY_MAX:
        raise InvalidInput(f"Query must be {QUERY_MIN}–{QUERY_MAX} characters.", code="invalid_query")
    url = (url or "").strip()
    check_url(url)
    return url, query


def check_url(url: str):
    """Static URL checks (no network). Returns the parsed URL."""
    if not url or len(url) > MAX_URL_LEN:
        raise InvalidInput("Enter a URL up to 2048 characters.", code="invalid_url")
    try:
        parts = urlsplit(url)
        port = parts.port  # raises ValueError for junk like :99999
    except ValueError:
        raise InvalidInput("That URL could not be parsed.", code="invalid_url")
    if parts.scheme.lower() not in ALLOWED_SCHEMES:
        raise InvalidInput("Only http and https URLs can be audited.", code="invalid_scheme")
    if not parts.hostname:
        raise InvalidInput("The URL has no host name.", code="invalid_url")
    if parts.username or parts.password:
        raise InvalidInput("URLs with a username or password are not allowed.", code="invalid_url")
    if port is not None and port not in ALLOWED_PORTS:
        raise BlockedHost("Only the standard web ports (80 and 443) are allowed.", code="blocked_port")
    return parts


# ---------------------------------------------------------------- SSRF guard


def is_public_ip(ip: ipaddress.IPv4Address | ipaddress.IPv6Address) -> bool:
    """True only for globally routable unicast addresses.

    `is_global` is False for private (10/8, 172.16/12, 192.168/16, fc00::/7), loopback,
    link-local (169.254/16, which holds the cloud metadata service), carrier-grade NAT (100.64/10),
    reserved and unspecified ranges. IPv6 forms that wrap an IPv4 address are unwrapped first,
    so ::ffff:127.0.0.1 is judged as 127.0.0.1.
    """
    if ip.version == 6:
        if ip.ipv4_mapped is not None:
            return is_public_ip(ip.ipv4_mapped)
        if ip.sixtofour is not None:
            return is_public_ip(ip.sixtofour)
        if ip in NAT64:
            return is_public_ip(ipaddress.IPv4Address(int(ip) & 0xFFFFFFFF))
    return ip.is_global and not ip.is_multicast


def system_resolver(host: str, port: int) -> list[str]:
    infos = socket.getaddrinfo(host, port, type=socket.SOCK_STREAM)
    return [info[4][0] for info in infos]


def resolve_public_ip(host: str, port: int, resolver: Resolver = system_resolver) -> str:
    """Resolve `host` and return one IP to connect to, or raise BlockedHost (403)."""
    host = host.strip("[]")
    try:
        literal = ipaddress.ip_address(host)
    except ValueError:
        literal = None

    if literal is not None:
        addrs = [literal]
    else:
        try:
            raw = resolver(host, port)
        except (socket.gaierror, UnicodeError, OSError):
            raise FetchFailed(f"Could not resolve host '{host}'.", code="dns_failed")
        addrs = []
        for a in raw:
            try:
                addrs.append(ipaddress.ip_address(a.split("%")[0]))  # drop IPv6 zone id
            except ValueError:
                continue
        if not addrs:
            raise FetchFailed(f"Could not resolve host '{host}'.", code="dns_failed")

    # Every address must be public: a name with one public and one private record is refused.
    if not all(is_public_ip(a) for a in addrs):
        raise BlockedHost("This address points to a private or internal network and can't be audited.")

    v4 = [a for a in addrs if a.version == 4]
    return str((v4 or addrs)[0])


# ---------------------------------------------------------------- fetching


def _pinned_request_parts(parts, ip: str) -> tuple[str, str]:
    """Build (url_with_ip, host_header) so the connection goes to the IP we checked."""
    scheme = parts.scheme.lower()
    default_port = 443 if scheme == "https" else 80
    port = parts.port or default_port
    ip_host = f"[{ip}]" if ":" in ip else ip
    netloc = ip_host if port == default_port else f"{ip_host}:{port}"
    path = parts.path or "/"
    if parts.query:
        path += "?" + parts.query
    host_header = parts.hostname if port == default_port else f"{parts.hostname}:{port}"
    return f"{scheme}://{netloc}{path}", host_header


_META_CHARSET = re.compile(rb"""<meta[^>]+charset=["']?\s*([A-Za-z0-9_\-]+)""", re.I)


def _decode(body: bytes, header_charset: str | None) -> str:
    """Charset from the HTTP header, else a <meta charset> in the first 4 KB, else UTF-8."""
    candidates = [header_charset]
    m = _META_CHARSET.search(body[:4096])
    if m:
        candidates.append(m.group(1).decode("ascii", "ignore"))
    for enc in candidates:
        if not enc:
            continue
        try:
            codecs.lookup(enc)
        except LookupError:
            continue
        return body.decode(enc, errors="replace")
    return body.decode("utf-8", errors="replace")


def fetch(
    url: str,
    *,
    resolver: Resolver = system_resolver,
    transport: httpx.BaseTransport | None = None,
) -> FetchResult:
    """Fetch one public HTML page under the PRD §4.1 limits (size cap raised to 5 MB). Raises an AuditError subclass on failure."""
    deadline = time.monotonic() + TIMEOUT_S
    current = url
    redirects: list[str] = []

    with httpx.Client(transport=transport, follow_redirects=False, trust_env=False) as client:
        for _ in range(MAX_REDIRECTS + 1):
            parts = check_url(current)
            scheme = parts.scheme.lower()
            port = parts.port or (443 if scheme == "https" else 80)
            ip = resolve_public_ip(parts.hostname, port, resolver)
            pinned_url, host_header = _pinned_request_parts(parts, ip)

            remaining = deadline - time.monotonic()
            if remaining <= 0:
                raise FetchFailed("The site took longer than 10 seconds to respond.", code="timeout")

            request = client.build_request(
                "GET",
                pinned_url,
                headers={
                    "Host": host_header,
                    "User-Agent": USER_AGENT,
                    "Accept": "text/html,application/xhtml+xml;q=0.9,*/*;q=0.1",
                    "Accept-Language": "en;q=1.0, *;q=0.5",
                },
                extensions={"sni_hostname": parts.hostname} if scheme == "https" else {},
                timeout=httpx.Timeout(remaining),
            )
            try:
                response = client.send(request, stream=True)
            except httpx.TimeoutException:
                raise FetchFailed("The site took longer than 10 seconds to respond.", code="timeout")
            except httpx.HTTPError as e:
                raise FetchFailed(f"Could not connect to the site ({type(e).__name__}).")

            try:
                if response.status_code in REDIRECT_CODES:
                    location = response.headers.get("location")
                    if not location:
                        raise FetchFailed("The site sent a redirect with no target.", code="bad_redirect")
                    current = urljoin(current, location)
                    redirects.append(current)
                    continue  # the loop re-checks scheme, port and IP for the new URL

                if response.status_code >= 400:
                    raise FetchFailed(f"The site returned HTTP {response.status_code}.", code="http_error")

                content_type = response.headers.get("content-type", "").split(";")[0].strip().lower()
                if content_type not in HTML_TYPES:
                    raise UnreadablePage(
                        f"Expected an HTML page but got '{content_type or 'unknown'}'.", code="not_html"
                    )

                declared = response.headers.get("content-length")
                if declared and declared.isdigit() and int(declared) > MAX_BYTES:
                    raise PageTooLarge(f"The page is larger than the {MAX_BYTES // (1024 * 1024)} MB limit.")

                body = bytearray()
                for chunk in response.iter_bytes():
                    body.extend(chunk)
                    if len(body) > MAX_BYTES:  # don't trust Content-Length: count what arrives
                        raise PageTooLarge(f"The page is larger than the {MAX_BYTES // (1024 * 1024)} MB limit.")
                    if time.monotonic() > deadline:  # stops slow-drip responses
                        raise FetchFailed("The site took longer than 10 seconds to respond.", code="timeout")
            except httpx.TimeoutException:
                raise FetchFailed("The site took longer than 10 seconds to respond.", code="timeout")
            except httpx.HTTPError as e:
                raise FetchFailed(f"The connection failed while reading the page ({type(e).__name__}).")
            finally:
                response.close()

            return FetchResult(
                requested_url=url,
                final_url=current,
                status_code=response.status_code,
                content_type=content_type,
                html=_decode(bytes(body), response.charset_encoding),
                size_bytes=len(body),
                redirects=redirects,
            )

    raise FetchFailed(f"Too many redirects (more than {MAX_REDIRECTS}).", code="too_many_redirects")
