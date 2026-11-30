"""Fournisseur DNS neutre (noop) : tests, dev local, DNS géré manuellement."""

from typing import Any


class NoopDnsProvider:
    @property
    def provider_name(self) -> str:
        return "noop"

    async def ensure_record(self, fqdn: str, ip: str, ttl: int = 300) -> dict[str, Any]:
        return {"fqdn": fqdn, "value": ip, "ttl": ttl, "provider": "noop", "created": False}

    async def delete_record(self, fqdn: str, ip: str) -> None:
        return None
