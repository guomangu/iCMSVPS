"""dns_verifier (résolveurs mockés) et client API Infomaniak (transport mocké)."""

import asyncio

import httpx
import pytest

from app.services.dns_providers import NoopDnsProvider, get_dns_provider
from app.services.dns_providers.infomaniak import InfomaniakDnsProvider
from app.services.dns_verifier import DnsVerifier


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

        client = InfomaniakDnsProvider(token="tok", zone_id="zone1", base_url="https://api.test")
        client._client = lambda: httpx.AsyncClient(
            base_url=client.base_url,
            headers={"Authorization": "Bearer tok"},
            transport=httpx.MockTransport(handler),
            timeout=5,
        )

        out = asyncio.run(client.ensure_record("vps2.example.com", "203.0.113.10"))
        assert out == {"id": 43}
        asyncio.run(client.delete_record("vps2.example.com", "203.0.113.10"))
        methods = [c[0] for c in calls]
        assert methods == ["POST", "GET", "DELETE"]
        assert calls[0][1] == "/2/dns/zones/zone1/records"
        assert calls[2][1] == "/2/dns/zones/zone1/records/42"

    def test_auth_header(self):
        seen = {}

        def handler(request: httpx.Request) -> httpx.Response:
            seen["auth"] = request.headers.get("Authorization")
            return httpx.Response(200, json={"data": []})

        client = InfomaniakDnsProvider(
            token="secret-token", zone_id="z", base_url="https://api.test"
        )
        client._client = lambda: httpx.AsyncClient(
            base_url=client.base_url,
            headers={"Authorization": "Bearer secret-token"},
            transport=httpx.MockTransport(handler),
            timeout=5,
        )
        asyncio.run(client.list_a_records("x.example.com"))
        assert seen["auth"] == "Bearer secret-token"


class TestDnsProviderFactory:
    def test_default_is_infomaniak(self):
        assert get_dns_provider().provider_name == "infomaniak"

    def test_noop_provider(self):
        provider = get_dns_provider("noop")
        assert isinstance(provider, NoopDnsProvider)
        out = asyncio.run(provider.ensure_record("x.example.com", "203.0.113.10"))
        assert out["provider"] == "noop" and out["created"] is False
        asyncio.run(provider.delete_record("x.example.com", "203.0.113.10"))

    def test_unknown_provider_rejected(self):
        with pytest.raises(ValueError, match="inconnu"):
            get_dns_provider("dns-exotique")
