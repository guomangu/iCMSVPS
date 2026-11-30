"""Verrous par tenant (asyncio.Lock) : sérialise les mutations concurrentes
sur un même tenant et évite les race conditions sur UID/ports."""

import asyncio
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager


class TenantLockManager:
    def __init__(self) -> None:
        self._locks: dict[str, asyncio.Lock] = {}
        self._registry_guard = asyncio.Lock()

    async def _get(self, tenant_id: str) -> asyncio.Lock:
        async with self._registry_guard:
            lock = self._locks.get(tenant_id)
            if lock is None:
                lock = asyncio.Lock()
                self._locks[tenant_id] = lock
            return lock

    @asynccontextmanager
    async def tenant_lock(self, tenant_id: str) -> AsyncIterator[asyncio.Lock]:
        lock = await self._get(tenant_id)
        async with lock:
            yield lock


locks = TenantLockManager()
