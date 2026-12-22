"""Request checks that stand in for a login.

The panel has no authentication by design: anyone on the LAN may use it. That leaves two ways in
from outside, and both are closed here.

* Direct access from the internet (a forwarded port, a VPS): only private client addresses are
  served, and only when the panel was addressed by a private name or address.
* A web page opened by someone on the LAN that sends requests to the panel (CSRF), or that points
  its own domain at the panel's address (DNS rebinding): state-changing requests need a custom
  header and a matching origin, and the Host header must be a local one.
"""

from __future__ import annotations

import ipaddress
from urllib.parse import urlsplit

from aiohttp import web

from .settings import Settings

LOCAL_SUFFIXES = (".local", ".lan", ".home", ".internal", ".home.arpa", ".localdomain", ".localhost")

SECURITY_HEADERS = {
    "Content-Security-Policy": (
        "default-src 'none'; script-src 'self'; style-src 'self'; img-src 'self' data:; "
        "connect-src 'self'; base-uri 'none'; form-action 'none'; frame-ancestors 'none'"
    ),
    "X-Content-Type-Options": "nosniff",
    "X-Frame-Options": "DENY",
    "Referrer-Policy": "no-referrer",
    "Cross-Origin-Resource-Policy": "same-origin",
    "Cross-Origin-Opener-Policy": "same-origin",
}


def _address(text: str):
    try:
        ip = ipaddress.ip_address(text.split("%", 1)[0])
    except ValueError:
        return None
    return getattr(ip, "ipv4_mapped", None) or ip


def _in_nets(ip, nets) -> bool:
    return any(ip.version == net.version and ip in net for net in nets)


def client_allowed(remote: str | None, settings: Settings) -> bool:
    ip = _address(remote or "")
    return ip is not None and _in_nets(ip, settings.allowed_nets)


def host_allowed(host_header: str | None, settings: Settings) -> bool:
    try:
        host = (urlsplit(f"//{host_header or ''}").hostname or "").rstrip(".").lower()
    except ValueError:
        return False
    if not host:
        return False
    if host in settings.allowed_hosts:
        return True
    ip = _address(host)
    if ip is not None:
        return _in_nets(ip, settings.allowed_nets)
    # A name without dots cannot be registered publicly, so it cannot be rebound to us.
    return "." not in host or host.endswith(LOCAL_SUFFIXES)


def same_origin(request: web.Request) -> bool:
    if request.headers.get("X-Panel-Request") != "1":
        return False
    if request.headers.get("Sec-Fetch-Site", "same-origin") != "same-origin":
        return False
    origin = request.headers.get("Origin")
    return origin is None or urlsplit(origin).netloc.lower() == request.host.lower()


@web.middleware
async def guard(request: web.Request, handler):
    settings: Settings = request.app["settings"]
    if not client_allowed(request.remote, settings):
        raise web.HTTPForbidden(text="The admin panel is only available on the local network.\n")
    if not host_allowed(request.headers.get("Host"), settings):
        raise web.HTTPForbidden(
            text="Unknown host name. Use the server's LAN address, or add this name to "
            "PANEL_ALLOWED_HOSTS.\n"
        )
    if request.method not in ("GET", "HEAD") and not same_origin(request):
        raise web.HTTPForbidden(text="Cross-site request refused.\n")
    return await handler(request)


async def add_headers(request: web.Request, response: web.StreamResponse) -> None:
    response.headers.update(SECURITY_HEADERS)
    response.headers.setdefault("Cache-Control", "no-store")
    response.headers.pop("Server", None)
