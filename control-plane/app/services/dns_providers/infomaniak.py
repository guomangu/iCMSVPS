"""Fournisseur DNS Infomaniak (API, enregistrements A) — implémentation par défaut."""

from typing import Any

import httpx

from app.config import get_settings


class InfomaniakDnsProvider:
    """Client API Infomaniak conforme au contrat DnsProvider (multi-nœuds : un A par nœud)."""

    def __init__(
        self,
        token: str | None = None,
        zone_id: str | None = None,
        base_url: str | None = None,
        timeout: float = 15.0,
    ) -> None:
        s = get_settings()
        self.token = token if token is not None else s.infomaniak_api_token
        self.zone_id = zone_id if zone_id is not None else s.infomaniak_zone_id
        self.base_url = (base_url or s.infomaniak_api_base).rstrip("/")
        self.timeout = timeout

    @property
    def provider_name(self) -> str:
        return "infomaniak"

    def _client(self) -> httpx.AsyncClient:
        return httpx.AsyncClient(
            base_url=self.base_url,
            timeout=self.timeout,
            headers={"Authorization": f"Bearer {self.token}"},
        )

    def _records_url(self) -> str:
        return f"/2/dns/zones/{self.zone_id}/records"

    async def list_a_records(self, fqdn: str) -> list[dict[str, Any]]:
        async with self._client() as client:
            resp = await client.get(self._records_url(), params={"fqdn": fqdn, "type": "A"})
            resp.raise_for_status()
            data = resp.json()
            return data.get("data", []) if isinstance(data, dict) else []

    async def ensure_record(self, fqdn: str, ip: str, ttl: int = 300) -> dict[str, Any]:
        async with self._client() as client:
            resp = await client.post(
                self._records_url(),
                json={"fqdn": fqdn, "type": "A", "value": ip, "ttl": ttl},
            )
            resp.raise_for_status()
            data = resp.json()
            return data.get("data", {}) if isinstance(data, dict) else {}

    async def delete_record(self, fqdn: str, ip: str) -> None:
        records = await self.list_a_records(fqdn)
        for record in records:
            if record.get("value") == ip:
                async with self._client() as client:
                    resp = await client.delete(f"{self._records_url()}/{record['id']}")
                    resp.raise_for_status()


# Alias rétrocompatible.
InfomaniakDnsClient = InfomaniakDnsProvider
