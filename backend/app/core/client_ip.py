# The client's IP address, for rate limits (story 2.2, D5, AD-6).
#
# Each proxy in front of the backend APPENDS the address it got the request from to
# X-Forwarded-For. Values the client wrote itself come first and may be fake.
#   Local / demo: 1 proxy (Caddy)       "fake?, client"            -> the last value
#   AWS:          2 proxies (story 8.5) "fake?, client, cloudfront" -> the 2nd from the right
# (CloudFront appends the visitor; the ALB then appends CloudFront's edge address.)
# TRUSTED_PROXY_HOPS says how many proxies there are; we count that many values from the right.
import hashlib
import ipaddress

from starlette.requests import Request

from app.core.settings import get_settings


def client_ip(request: Request) -> str:
    forwarded = request.headers.get("x-forwarded-for", "")
    values = [value.strip() for value in forwarded.split(",") if value.strip()]
    if values:
        # Fewer values than proxies: take the leftmost one there is (it was still added by a proxy).
        index = max(0, len(values) - get_settings().trusted_proxy_hops)
        try:
            ip = ipaddress.ip_address(values[index])
        except ValueError:
            ip = None  # not an IP: ignore the header
        if ip is not None:
            # "::ffff:1.2.3.4" is an IPv4 address in an IPv6 wrapper. Unwrap it first, or
            # every such client falls into the same block "::/64" and shares one limit.
            if ip.version == 6 and ip.ipv4_mapped:
                ip = ip.ipv4_mapped
            if ip.version == 6:
                # One home or phone gets a whole /64 block of IPv6 addresses, so we count
                # the block, not the single address.
                return str(ipaddress.ip_network(f"{ip}/64", strict=False))
            return str(ip)
    # No proxy header (tests, direct calls): use the socket's address.
    return request.client.host if request.client else "unknown"


def ip_hash(ip: str) -> str:
    """A one-way SHA-256 hash of an IP (Story 6.6). We store only this, never the IP itself.

    Equal IPs give equal hashes, so the per-IP request limit can still count them. (An IPv4 hash
    could be reversed by trying every address; it still keeps raw IPs out of tables and dumps.)"""
    return hashlib.sha256(ip.encode()).hexdigest()
