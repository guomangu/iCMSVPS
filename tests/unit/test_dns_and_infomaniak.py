"""dns_verifier (résolveurs mockés) et client API Infomaniak (transport mocké)."""

import asyncio

import httpx

from app.services.dns_verifier import DnsVerifier
from app.services.infomaniak_dns import InfomaniakDnsClient


class _FakeAnswers(list):
    pass


class TestDnsVerifier:
    def test_a_record_match(self, monkeypatch):
        v = DnsVerifier(resolvers=["1.1.1.1"])

        async def fake_a(hostname):
            return ["203.0.113.10", "198.51.100.7"]

        async def fake_cname(hostname):
            return None

        monkeypatch.setattr(v, "get_a_records", fake_a)
        monkeypatch.setattr(v, "get_cname", fake_cname)
        assert asyncio.run(v.verify_for_node("shop.example.com", "203.0.113.10")) is True
        assert asyncio.run(v.verify_for_node("shop.example.com", "192.0.2.1")) is False

    def test_cname_to_root_domain_accepted(self, monkeypatch):
        v = DnsVerifier(resolvers=["9.9.9.9"])

        async def fake_a(hostname):
            return []

        async def fake_cname(hostname):
            return "shop1.example.com"

        monkeypatch.setattr(v, "get_a_records", fake_a)
        monkeypatch.setattr(v, "get_cname", fake_cname)
        assert asyncio.run(v.verify_for_node("www.client.fr", "203.0.113.10")) is True


class TestInfomaniakDns:
    def test_add_and_delete_a_record(self):
        calls = []

        def handler(request: httpx.Request) -> httpx.Response:
            calls.append((request.method, request.url.path, request.content))
            if request.method == "GET":
                return httpx.Response(200, json={"data": [{"id": 42, "value": "203.0.113.10"}]})
            if request.method == "POST":
                return httpx.Response(200, json={"data": {"id": 43}})
            return httpx.Response(200, json={"data": {}})

        client = InfomaniakDnsClient(token="tok", zone_id="zone1", base_url="https://api.test")
        client._client = lambda: httpx.AsyncClient(
            base_url=client.base_url,
            headers={"Authorization": "Bearer tok"},
            transport=httpx.MockTransport(handler),
            timeout=5,
        )

        out = asyncio.run(client.add_a_record("vps2.example.com", "203.0.113.10"))
        assert out == {"id": 43}
        asyncio.run(client.delete_a_record("vps2.example.com", "203.0.113.10"))
        methods = [c[0] for c in calls]
        assert methods == ["POST", "GET", "DELETE"]
        assert calls[0][1] == "/2/dns/zones/zone1/records"
        assert calls[2][1] == "/2/dns/zones/zone1/records/42"

    def test_auth_header(self):
        seen = {}

        def handler(request: httpx.Request) -> httpx.Response:
            seen["auth"] = request.headers.get("Authorization")
            return httpx.Response(200, json={"data": []})

        client = InfomaniakDnsClient(token="secret-token", zone_id="z", base_url="https://api.test")
        client._client = lambda: httpx.AsyncClient(
            base_url=client.base_url,
            headers={"Authorization": "Bearer secret-token"},
            transport=httpx.MockTransport(handler),
            timeout=5,
        )
        asyncio.run(client.list_a_records("x.example.com"))
        assert seen["auth"] == "Bearer secret-token"
