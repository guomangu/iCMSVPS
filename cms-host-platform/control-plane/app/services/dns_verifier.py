"""Vérification DNS via des résolveurs publics (1.1.1.1, 9.9.9.9) avant
toute injection de route Caddy : A -> IP publique du nœud, ou
CNAME -> sous-domaine par défaut du tenant."""

import asyncio
from typing import Any

import dns.resolver

from app.config import get_settings


class DnsVerifier:
    def __init__(self, resolvers: list[str] | None = None, timeout: float | None = None) -> None:
        s = get_settings()
        self.resolvers = resolvers or s.dns_resolvers
        self.timeout = timeout if timeout is not None else s.dns_timeout

    def _make_resolver(self) -> dns.resolver.Resolver:
        resolver = dns.resolver.Resolver(configure=False)
        resolver.nameservers = list(self.resolvers)
        resolver.lifetime = self.timeout
        return resolver

    async def _resolve(self, qname: str, rdtype: str) -> list[str]:
        resolver = self._make_resolver()
        loop = asyncio.get_running_loop()
        answers = await loop.run_in_executor(None, lambda: resolver.resolve(qname, rdtype))
        return [str(rdata) for rdata in answers]

    async def get_a_records(self, hostname: str) -> list[str]:
        try:
            return await self._resolve(hostname, "A")
        except Exception:
            return []

    async def get_cname(self, hostname: str) -> str | None:
        try:
            records = await self._resolve(hostname, "CNAME")
            return records[0].rstrip(".") if records else None
        except Exception:
            return None

    async def verify_for_node(self, hostname: str, node_public_ip: str) -> bool:
        """True si un A pointe vers l'IP du nœud (ou CNAME vers le sous-domaine)."""
        a_records = await self.get_a_records(hostname)
        if node_public_ip in a_records:
            return True
        cname = await self.get_cname(hostname)
        return bool(cname and cname.endswith(get_settings().root_domain))

    async def verify_any(self, hostname: str, allowed: set[str]) -> bool:
        a_records = await self.get_a_records(hostname)
        return bool(set(a_records) & allowed)


def verifier_payload(verifier: DnsVerifier, hostname: str, ips: list[str]) -> dict[str, Any]:
    return {"hostname": hostname, "resolved_a": ips, "resolvers": verifier.resolvers}
