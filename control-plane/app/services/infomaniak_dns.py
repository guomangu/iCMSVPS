"""Shim de rétrocompatibilité : l'implémentation vit dans
dns_providers/infomaniak.py. Préférer `dns_providers.get_dns_provider()`."""

from app.services.dns_providers.infomaniak import (  # noqa: F401
    InfomaniakDnsClient,
    InfomaniakDnsProvider,
)
