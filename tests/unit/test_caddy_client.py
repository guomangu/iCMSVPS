"""Client Caddy : payloads JSON des routes (actif/suspendu) et appels API mockés."""

import asyncio
import json

import httpx

from app.services.caddy_client import (
    CaddyClient,
    active_route,
    suspended_route_file,
    tenant_route_id,
)


class TestRouteBuilders:
    def test_active_route_shape(self):
        route = active_route("shop1", "shop1.example.com", 20001)
        assert route["@id"] == tenant_route_id("shop1")
        assert route["match"] == [{"host": ["shop1.example.com"]}]
        handle = route["handle"][0]
        assert handle["handler"] == "reverse_proxy"
        assert handle["upstreams"] == [{"dial": "127.0.0.1:20001"}]
        json.dumps(route)  # sérialisable

    def test_suspended_route_503(self):
        route = suspended_route_file("shop1", "shop1.example.com", "/etc/caddy/suspended.html")
        assert route["@id"] == tenant_route_id("shop1")
        sub = route["handle"][0]
        assert sub["handler"] == "subroute"
        file_server = sub["routes"][0]["handle"][1]
        assert file_server["handler"] == "file_server"
        assert file_server["status_code"] == 503
        assert file_server["root"] == "/etc/caddy"


class TestCaddyApiCalls:
    def _client(self, handler) -> CaddyClient:
        transport = httpx.MockTransport(handler)
        client = CaddyClient(base_url="http://caddy.test:2019")
        client._client = lambda: httpx.AsyncClient(
            base_url=client.base_url, transport=transport, timeout=5
        )
        return client

    def test_put_route_upsert(self):
        calls = []

        def handler(request: httpx.Request) -> httpx.Response:
            calls.append((request.method, request.url.path, json.loads(request.content)))
            return httpx.Response(200, json={})

        client = self._client(handler)
        asyncio.run(client.add_tenant_route("shop1", "shop1.example.com", 20001))
        method, path, body = calls[0]
        assert method == "PUT"
        assert path == f"/id/{tenant_route_id('shop1')}"
        assert "@id" not in body
        assert body["handle"][0]["upstreams"][0]["dial"] == "127.0.0.1:20001"

    def test_delete_route_tolerates_404(self):
        def handler(request: httpx.Request) -> httpx.Response:
            return httpx.Response(404)

        client = self._client(handler)
        asyncio.run(client.remove_tenant_route("shop1"))  # ne doit pas lever

    def test_suspend_then_unsuspend(self):
        seen = []

        def handler(request: httpx.Request) -> httpx.Response:
            seen.append(json.loads(request.content))
            return httpx.Response(200, json={})

        client = self._client(handler)
        asyncio.run(client.suspend_tenant_route("shop1", "shop1.example.com"))
        asyncio.run(client.unsuspend_tenant_route("shop1", "shop1.example.com", 20001))
        assert seen[0]["handle"][0]["handler"] == "subroute"
        assert seen[1]["handle"][0]["handler"] == "reverse_proxy"
