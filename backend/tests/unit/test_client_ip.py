# Unit tests for client_ip (story 2.2, D5, AD-6). The proxy (Caddy or the AWS ALB) puts the
# real client IP at the END of X-Forwarded-For. Values before it may be written by the client.
import hashlib

import pytest
from starlette.requests import Request

from app.core.client_ip import client_ip, ip_hash
from app.core.settings import get_settings


@pytest.fixture(autouse=True)
def settings_env(monkeypatch):
    """client_ip reads TRUSTED_PROXY_HOPS from Settings, and Settings needs these two to start.
    The cache is cleared before and after, so each test sees its own env."""
    monkeypatch.setenv("DATABASE_URL", "postgresql+psycopg://unused/unused")
    monkeypatch.setenv("REDIS_URL", "redis://unused:6379/0")
    monkeypatch.delenv("TRUSTED_PROXY_HOPS", raising=False)
    get_settings.cache_clear()
    yield monkeypatch
    get_settings.cache_clear()


def hops(monkeypatch, count: int) -> None:
    monkeypatch.setenv("TRUSTED_PROXY_HOPS", str(count))
    get_settings.cache_clear()


def request(forwarded: str | None = None, client: tuple[str, int] | None = ("172.18.0.5", 5000)) -> Request:
    headers = [(b"x-forwarded-for", forwarded.encode())] if forwarded is not None else []
    return Request({"type": "http", "headers": headers, "client": client})


def test_rightmost_value_wins():
    # A client wrote "1.2.3.4" itself; the proxy appended the real one.
    assert client_ip(request("1.2.3.4, 10.0.0.9")) == "10.0.0.9"


def test_spaces_are_stripped():
    assert client_ip(request(" 10.0.0.9 ")) == "10.0.0.9"


def test_value_that_is_not_an_ip_falls_back_to_the_socket():
    assert client_ip(request("garbage")) == "172.18.0.5"


def test_no_header_uses_the_socket():
    assert client_ip(request()) == "172.18.0.5"


def test_no_header_and_no_client_is_unknown():
    assert client_ip(request(client=None)) == "unknown"


def test_ipv6_is_grouped_by_its_slash_64():
    # One home or phone gets a whole /64 block, so each address alone is easy to change.
    assert client_ip(request("2001:db8::1")) == "2001:db8::/64"
    assert client_ip(request("2001:db8::ffff")) == "2001:db8::/64"


def test_ipv4_mapped_ipv6_is_treated_as_ipv4():
    # "::ffff:1.2.3.4" is an IPv4 address in an IPv6 wrapper. Without unwrapping it,
    # every such client lands in the same block "::/64" and shares one rate limit.
    assert client_ip(request("::ffff:1.2.3.4")) == "1.2.3.4"


def test_ip_hash_is_sha256_hex():
    # Story 6.6: we store only this one-way hash of an IP, never the IP itself.
    assert ip_hash("1.2.3.4") == hashlib.sha256(b"1.2.3.4").hexdigest()


# Story 8.5: on AWS a request passes TWO proxies. CloudFront appends the visitor's IP, then the ALB
# appends CloudFront's own (edge) IP. So the visitor is the second value from the right.
def test_one_hop_uses_the_last_value(settings_env):
    hops(settings_env, 1)
    assert client_ip(request("9.9.9.9, 1.2.3.4")) == "1.2.3.4"


def test_two_hops_uses_the_value_cloudfront_added(settings_env):
    # 9.9.9.9: faked by the visitor. 1.2.3.4: the visitor (added by CloudFront).
    # 5.6.7.8: CloudFront's edge (added by the ALB).
    hops(settings_env, 2)
    assert client_ip(request("9.9.9.9, 1.2.3.4, 5.6.7.8")) == "1.2.3.4"


def test_two_hops_with_one_value_uses_it(settings_env):
    hops(settings_env, 2)
    assert client_ip(request("1.2.3.4")) == "1.2.3.4"
