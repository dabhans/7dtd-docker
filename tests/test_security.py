import pytest

from panel.security import client_allowed, host_allowed
from panel.settings import Settings


@pytest.mark.parametrize(
    "address", ["127.0.0.1", "192.168.1.20", "10.1.2.3", "172.18.0.1", "::1", "fe80::1%eth0", "::ffff:192.168.1.2"]
)
def test_private_clients_are_served(address):
    assert client_allowed(address, Settings())


@pytest.mark.parametrize("address", ["8.8.8.8", "172.32.0.1", "2001:4860::1", "::ffff:8.8.8.8", "", None, "junk"])
def test_public_clients_are_refused(address):
    assert not client_allowed(address, Settings())


@pytest.mark.parametrize(
    "host", ["192.168.1.5:8090", "localhost", "[::1]:8090", "docker-server:8090", "7dtd.lan", "NAS.local", "games.example.com"]
)
def test_local_hosts_are_served(host):
    assert host_allowed(host, Settings(allowed_hosts=["games.example.com"]))


@pytest.mark.parametrize("host", ["evil.example.com", "8.8.8.8:8090", "local.evil.com", "192.168.1.5.nip.io", "", None, "[bad"])
def test_foreign_hosts_are_refused(host):
    assert not host_allowed(host, Settings())


async def test_rebinding_and_cross_site_requests_are_refused(make_client):
    client = await make_client()
    assert (await client.get("/api/status")).status == 200
    assert (await client.get("/api/status", headers={"Host": "evil.example.com"})).status == 403

    async def post(**headers):
        return (await client.post("/api/mods/delete", json={"folder": "x"}, headers=headers)).status

    host = f"{client.host}:{client.port}"
    assert await post(Origin=f"http://{host}") == 400  # let through, but there is no such mod
    assert await post(Origin="http://evil.example.com") == 403
    assert await post(Origin="null") == 403
    assert await post(**{"Sec-Fetch-Site": "cross-site"}) == 403
    assert await post(**{"X-Panel-Request": ""}) == 403


async def test_security_headers(make_client):
    client = await make_client()
    for path in ("/", "/static/app.js", "/api/status", "/nope"):
        headers = (await client.get(path)).headers
        assert "default-src 'none'" in headers["Content-Security-Policy"]
        assert headers["X-Frame-Options"] == "DENY"
        assert "Server" not in headers


async def test_static_files_do_not_leak(make_client):
    client = await make_client()
    for path in ("/static/../app.py", "/static/%2e%2e/app.py", "/static/..%2fapp.py"):
        assert (await client.get(path)).status in (403, 404)
