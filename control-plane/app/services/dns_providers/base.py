"""Contrat minimal d'un fournisseur DNS (DnsProvider).

Objectif : découpler le Control Plane d'Infomaniak pour pouvoir ajouter
Cloudflare, OVH ou un mode manuel (noop) sans toucher le reste du code."""

from typing import Any, Protocol


class DnsProvider(Protocol):
    @property
    def provider_name(self) -> str: ...

    async def ensure_record(self, fqdn: str, ip: str, ttl: int = 300) -> dict[str, Any]:
        """Crée (ou vérifie) un enregistrement A fqdn -> ip."""
        ...

    async def delete_record(self, fqdn: str, ip: str) -> None:
        """Supprime l'enregistrement A fqdn -> ip s'il existe."""
        ...
