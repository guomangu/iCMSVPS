"""Scaling à chaud : cgroups v2 (CPUQuota/MemoryMax/TasksMax/IOWeight) via
`systemctl set-property user-<uid>.slice`, quota disque Btrfs (qgroup limit)
avec refus propre (409) si réduction < usage courant, et métriques temps réel."""

import json

from fastapi import HTTPException, status
from sqlalchemy.orm import Session

from app.config import get_settings
from app.models import Tenant
from app.services.node_executor import NodeExecutor


class ResourceScaler:
    def __init__(self, db: Session, executor: NodeExecutor | None = None) -> None:
        self.db = db
        self.executor = executor or NodeExecutor()
        self.settings = get_settings()

    async def read_usage(self, node, uid: int) -> dict:
        r = await self.executor.execute(node, "read-usage", str(uid), self.settings.tenants_root)
        if not r.ok:
            raise HTTPException(status.HTTP_502_BAD_GATEWAY, f"lecture usage: {r.stderr.strip()}")
        return json.loads(r.stdout) if r.stdout.strip() else {}

    async def scale(
        self,
        tenant: Tenant,
        node,
        cpu: int | None,
        memory_mb: int | None,
        disk_gb: int | None,
        io_weight: int | None,
        tasks_max: int | None,
    ) -> Tenant:
        if disk_gb is not None and disk_gb < tenant.disk_quota_gb:
            usage = await self.read_usage(node, tenant.uid)
            used_gb = float(usage.get("disk_used_gb", 0))
            if disk_gb < used_gb:
                raise HTTPException(
                    status_code=status.HTTP_409_CONFLICT,
                    detail=(
                        f"réduction disque refusée : quota demandé {disk_gb} Go "
                        f"< usage courant {used_gb:.2f} Go"
                    ),
                )
        new_cpu = cpu if cpu is not None else tenant.cpu_quota_percent
        new_mem = memory_mb if memory_mb is not None else tenant.memory_max_mb
        new_disk = disk_gb if disk_gb is not None else tenant.disk_quota_gb
        new_io = io_weight if io_weight is not None else tenant.io_weight
        new_tasks = tasks_max if tasks_max is not None else tenant.tasks_max
        r = await self.executor.execute(
            node,
            "set-cgroups",
            str(tenant.uid),
            str(new_cpu),
            str(new_mem),
            str(new_io),
            str(new_tasks),
        )
        if not r.ok:
            raise HTTPException(status.HTTP_502_BAD_GATEWAY, f"set-cgroups: {r.stderr.strip()}")
        if disk_gb is not None:
            r = await self.executor.execute(
                node, "set-btrfs-quota", str(tenant.uid), str(new_disk), self.settings.tenants_root
            )
            if not r.ok:
                raise HTTPException(status.HTTP_502_BAD_GATEWAY, f"quota btrfs: {r.stderr.strip()}")
        tenant.cpu_quota_percent = new_cpu
        tenant.memory_max_mb = new_mem
        tenant.disk_quota_gb = new_disk
        tenant.io_weight = new_io
        tenant.tasks_max = new_tasks
        self.db.commit()
        return tenant

    async def metrics(self, tenant: Tenant, node) -> dict:
        usage = await self.read_usage(node, tenant.uid)
        r = await self.executor.execute(
            node, "read-metrics", str(tenant.uid), self.settings.tenants_root
        )
        live = json.loads(r.stdout) if r.ok and r.stdout.strip() else {}
        return {
            "tenant": tenant.slug,
            "status": tenant.status,
            "limits": {
                "cpu_quota_percent": tenant.cpu_quota_percent,
                "memory_max_mb": tenant.memory_max_mb,
                "disk_quota_gb": tenant.disk_quota_gb,
                "io_weight": tenant.io_weight,
                "tasks_max": tenant.tasks_max,
            },
            "usage": usage,
            "containers": live.get("containers", []),
            "memory_current_bytes": live.get("memory_current_bytes"),
            "cpu_usage": live.get("cpu_usage"),
        }
