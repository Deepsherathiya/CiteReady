"""Offline tests for core/fetch.py. DNS and HTTP are both faked: no real network calls."""

import ipaddress

import httpx
import pytest

from core import fetch as F
from core.errors import BlockedHost, FetchFailed, InvalidInput, PageTooLarge, UnreadablePage

PUBLIC_IP = "93.184.215.14"
HTML = b"<html><head><title>ok</title></head><body><p>hello</p></body></html>"


def fake_resolver(table: dict[str, list[str]]):
    def resolve(host, port):
        if host not in table:
            raise OSError("no such host")
        return table[host]
    return resolve


PUBLIC_DNS = fake_resolver({"site.test": [PUBLIC_IP], "other.test": ["151.101.1.69"]})


def transport(handler):
    return httpx.MockTransport(handler)


def html_response(body=HTML, **headers):
    return httpx.Response(200, headers={"content-type": "text/html; charset=utf-8", **headers}, content=body)


# ---------------------------------------------------------------- input validation


@pytest.mark.parametrize("url", [
    "ftp://site.test/file",
    "file:///etc/passwd",
    "javascript:alert(1)",
    "site.test/no-scheme",
    "",
    "https://user:pw@site.test/",
    "https://site.test:99999/",
    "https://" + "a" * 2100 + ".test/",
])
def test_rejects_bad_urls(url):
    with pytest.raises(InvalidInput):
        F.validate_input(url, "a valid query")


def test_rejects_non_standard_port():
    with pytest.raises(BlockedHost):
        F.validate_input("http://site.test:8080/", "a valid query")


@pytest.mark.parametrize("query", ["", "ab", "  ab  ", "x" * 201])
def test_rejects_bad_queries(query):
    with pytest.raises(InvalidInput):
        F.validate_input("https://site.test/", query)


def test_accepts_and_strips_valid_input():
    assert F.validate_input("  https://site.test/a?b=1 ", "  how to pick a CRM ") == (
        "https://site.test/a?b=1", "how to pick a CRM")


# ---------------------------------------------------------------- SSRF guard


@pytest.mark.parametrize("ip", [
    "127.0.0.1", "10.0.0.1", "172.16.5.4", "192.168.1.1", "169.254.169.254", "100.64.0.1",
    "0.0.0.0", "224.0.0.1", "255.255.255.255",
    "::1", "fe80::1", "fd00:ec2::254", "::ffff:127.0.0.1", "::ffff:169.254.169.254",
    "64:ff9b::7f00:1", "2002:7f00:1::",
])
def test_internal_ips_are_not_public(ip):
    assert not F.is_public_ip(ipaddress.ip_address(ip))


@pytest.mark.parametrize("ip", ["93.184.215.14", "8.8.8.8", "2606:4700:4700::1111"])
def test_public_ips_are_public(ip):
    assert F.is_public_ip(ipaddress.ip_address(ip))


@pytest.mark.parametrize("host", ["127.0.0.1", "169.254.169.254", "[::1]", "10.1.2.3"])
def test_ip_literal_urls_blocked(host):
    with pytest.raises(BlockedHost):
        F.fetch(f"http://{host}/", resolver=PUBLIC_DNS, transport=transport(lambda r: html_response()))


def test_name_resolving_to_loopback_blocked():
    dns = fake_resolver({"localhost": ["127.0.0.1"], "evil.test": ["10.0.0.5"]})
    for url in ("http://localhost/", "https://evil.test/"):
        with pytest.raises(BlockedHost):
            F.fetch(url, resolver=dns, transport=transport(lambda r: html_response()))


def test_name_with_one_private_record_blocked():
    dns = fake_resolver({"mixed.test": [PUBLIC_IP, "192.168.0.10"]})
    with pytest.raises(BlockedHost):
        F.resolve_public_ip("mixed.test", 443, dns)


def test_unresolvable_host_is_fetch_failure():
    with pytest.raises(FetchFailed) as e:
        F.fetch("https://nowhere.test/", resolver=PUBLIC_DNS, transport=transport(lambda r: html_response()))
    assert e.value.code == "dns_failed"


# ---------------------------------------------------------------- fetching


def test_connects_to_checked_ip_with_original_host_header():
    seen = {}

    def handler(request):
        seen["host"] = request.url.host
        seen["host_header"] = request.headers["host"]
        seen["ua"] = request.headers["user-agent"]
        seen["sni"] = request.extensions.get("sni_hostname")
        return html_response()

    r = F.fetch("https://site.test/page?q=1", resolver=PUBLIC_DNS, transport=transport(handler))
    assert seen == {"host": PUBLIC_IP, "host_header": "site.test", "ua": F.USER_AGENT, "sni": "site.test"}
    assert r.final_url == "https://site.test/page?q=1"
    assert "hello" in r.html


def test_follows_public_redirects():
    def handler(request):
        if request.url.path == "/old":
            return httpx.Response(301, headers={"location": "https://other.test/new"})
        return html_response()

    r = F.fetch("https://site.test/old", resolver=PUBLIC_DNS, transport=transport(handler))
    assert r.final_url == "https://other.test/new"
    assert r.redirects == ["https://other.test/new"]


@pytest.mark.parametrize("target", [
    "http://169.254.169.254/latest/meta-data/",
    "http://127.0.0.1/admin",
    "http://[::1]/",
])
def test_redirect_to_internal_address_blocked(target):
    def handler(request):
        return httpx.Response(302, headers={"location": target})

    with pytest.raises(BlockedHost):
        F.fetch("https://site.test/", resolver=PUBLIC_DNS, transport=transport(handler))


def test_redirect_to_other_scheme_rejected():
    handler = lambda r: httpx.Response(302, headers={"location": "file:///etc/passwd"})
    with pytest.raises(InvalidInput):
        F.fetch("https://site.test/", resolver=PUBLIC_DNS, transport=transport(handler))


def test_too_many_redirects():
    calls = {"n": 0}

    def handler(request):
        calls["n"] += 1
        return httpx.Response(302, headers={"location": f"/hop{calls['n']}"})

    with pytest.raises(FetchFailed) as e:
        F.fetch("https://site.test/", resolver=PUBLIC_DNS, transport=transport(handler))
    assert e.value.code == "too_many_redirects"
    assert calls["n"] == F.MAX_REDIRECTS + 1


def test_rejects_non_html():
    handler = lambda r: httpx.Response(200, headers={"content-type": "application/pdf"}, content=b"%PDF")
    with pytest.raises(UnreadablePage):
        F.fetch("https://site.test/doc.pdf", resolver=PUBLIC_DNS, transport=transport(handler))


def test_rejects_large_declared_size():
    big = b"x" * (F.MAX_BYTES + 1)
    with pytest.raises(PageTooLarge):
        F.fetch("https://site.test/", resolver=PUBLIC_DNS, transport=transport(lambda r: html_response(big)))


def test_rejects_large_streamed_body_without_content_length():
    def handler(request):
        chunks = iter([b"x" * (1024 * 1024)] * (F.MAX_BYTES // (1024 * 1024) + 1))  # chunked, no Content-Length
        return httpx.Response(200, headers={"content-type": "text/html"}, content=chunks)

    with pytest.raises(PageTooLarge):
        F.fetch("https://site.test/", resolver=PUBLIC_DNS, transport=transport(handler))


def test_accepts_page_between_old_and_new_cap():
    body = b"<html><body>" + b"<div class='x'>word</div>" * (3 * 1024 * 1024 // 25) + b"</body></html>"
    r = F.fetch("https://site.test/", resolver=PUBLIC_DNS, transport=transport(lambda req: html_response(body)))
    assert 2 * 1024 * 1024 < r.size_bytes <= F.MAX_BYTES


def test_http_error_status_is_fetch_failure():
    with pytest.raises(FetchFailed) as e:
        F.fetch("https://site.test/", resolver=PUBLIC_DNS, transport=transport(lambda r: httpx.Response(404)))
    assert e.value.code == "http_error"


def test_connection_error_is_fetch_failure():
    def handler(request):
        raise httpx.ConnectError("refused")

    with pytest.raises(FetchFailed):
        F.fetch("https://site.test/", resolver=PUBLIC_DNS, transport=transport(handler))


def test_decodes_meta_charset():
    body = '<html><head><meta charset="windows-1252"></head><body>caf\xe9</body></html>'.encode("cp1252")
    handler = lambda r: httpx.Response(200, headers={"content-type": "text/html"}, content=body)
    r = F.fetch("https://site.test/", resolver=PUBLIC_DNS, transport=transport(handler))
    assert "café" in r.html
