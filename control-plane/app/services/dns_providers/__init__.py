"""Fabrique de fournisseurs DNS, pilotée par `DNS_PROVIDER` (défaut: infomaniak)."""

from app.config import get_settings
from app.services.dns_providers.base import DnsProvider
from app.services.dns_providers.infomaniak import InfomaniakDnsProvider
from app.services.dns_providers.noop import NoopDnsProvider

__all__ = ["DnsProvider", "InfomaniakDnsProvider", "NoopDnsProvider", "get_dns_provider"]


def get_dns_provider(name: str | None = None) -> DnsProvider:
    provider = name or get_settings().dns_provider
    if provider == "infomaniak":
        return InfomaniakDnsProvider()
    if provider in ("noop", "manual", "none"):
        return NoopDnsProvider()
    raise ValueError(f"fournisseur DNS inconnu: {provider!r} (attendu: infomaniak|noop)")
