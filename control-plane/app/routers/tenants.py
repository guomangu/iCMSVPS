"""Routeur /tenants : CRUD, suspend/unsuspend, resources, admin-password,
logs, metrics, backups. Inclut les endpoints ajoutés par l'audit (password, logs)."""

import secrets
from contextlib import suppress

from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException, Query, status
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.auth import (
    audit,
    enforce_ai_ceilings,
    enforce_tenant_ownership,
    get_tenant_or_404,
    require_permission,
)
from app.config import get_settings
from app.database import get_db
from app.locking import locks
from app.models import ApiKey, Job, Node, Tenant
from app.schemas import PasswordChange, SuspendRequest, TenantCreate, TenantScale
from app.services.backup_manager import BackupManager
from app.services.caddy_client import CaddyClient
from app.services.cms_templates import has_capability, load_manifest
from app.services.resource_scaler import ResourceScaler
from app.services.tenant_provisioner import TenantProvisioner

router = APIRouter(prefix="/tenants", tags=["tenants"])


def _node(db: Session, node_id: int | None) -> Node:
    if node_id is None:
        node = db.execute(select(Node).where(Node.is_local.is_(True))).scalars().first()
    else:
        node = db.get(Node, node_id)
    if node is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "nœud introuvable")
    return node


@router.post("", status_code=status.HTTP_201_CREATED)
async def create_tenant(
    spec: TenantCreate,
    background: BackgroundTasks,
    async_: bool = Query(False, alias="async"),
    db: Session = Depends(get_db),
    key: ApiKey = Depends(require_permission("tenants:create")),
) -> dict:
    enforce_ai_ceilings(key, spec.cpu_quota_percent, spec.memory_max_mb, spec.disk_quota_gb)
    node = _node(db, spec.node_id)
    provisioner = TenantProvisioner(db)
    async with locks.tenant_lock(spec.slug):
        if db.get(Tenant, spec.slug) is not None:
            raise HTTPException(status.HTTP_409_CONFLICT, "slug déjà existant")
        # tenant_id=None : le tenant n'existe pas encore (FK), le provisioner
        # le renseigne après l'allocation.
        job = Job(
            id=secrets.token_hex(16),
            job_type="provision",
            tenant_id=None,
            status="pending",
            progress_step="queued",
        )
        db.add(job)
        db.commit()
        if async_:

            async def _run() -> None:
                with suppress(Exception):
                    await provisioner.provision(spec, node, job)

            background.add_task(_run)
            return {"job_id": job.id, "status": "accepted"}
        tenant = await provisioner.provision(spec, node, job)
        audit(
            db,
            f"api:{key.name}",
            "tenant.create",
            tenant.slug,
            {"cms_type": spec.cms_type, "uid": tenant.uid},
        )
        return {
            "tenant": tenant.slug,
            "status": tenant.status,
            "job_id": job.id,
            "url": f"https://{tenant.default_subdomain}",
        }


@router.get("")
async def list_tenants(
    status_filter: str | None = Query(None, alias="status"),
    db: Session = Depends(get_db),
    key: ApiKey = Depends(require_permission("tenants:read")),
) -> list[dict]:
    q = select(Tenant)
    if status_filter:
        q = q.where(Tenant.status == status_filter)
    if key.scope == "client":
        q = q.where(Tenant.slug == key.allowed_tenant_id)
    tenants = db.execute(q).scalars().all()
    return [
        {
            "slug": t.slug,
            "cms_type": t.cms_type,
            "status": t.status,
            "uid": t.uid,
            "default_subdomain": t.default_subdomain,
        }
        for t in tenants
    ]


@router.get("/{tenant_id}")
async def get_tenant(
    tenant_id: str,
    db: Session = Depends(get_db),
    key: ApiKey = Depends(require_permission("tenants:read")),
) -> dict:
    enforce_tenant_ownership(key, tenant_id)
    t = get_tenant_or_404(db, tenant_id)
    return {
        "slug": t.slug,
        "cms_type": t.cms_type,
        "status": t.status,
        "uid": t.uid,
        "node_id": t.node_id,
        "published_port": t.published_port,
        "default_subdomain": t.default_subdomain,
        "cpu_quota_percent": t.cpu_quota_percent,
        "memory_max_mb": t.memory_max_mb,
        "disk_quota_gb": t.disk_quota_gb,
        "io_weight": t.io_weight,
        "tasks_max": t.tasks_max,
        "capabilities": load_manifest(t.cms_type).get("capabilities", []),
    }


@router.delete("/{tenant_id}", status_code=status.HTTP_202_ACCEPTED)
async def delete_tenant(
    tenant_id: str,
    final_backup: bool = Query(True),
    db: Session = Depends(get_db),
    key: ApiKey = Depends(require_permission("tenants:delete")),
) -> dict:
    """Suppression définitive. Le scope ai_agent n'a PAS cette permission (403)."""
    enforce_tenant_ownership(key, tenant_id)
    t = get_tenant_or_404(db, tenant_id)
    node = db.get(Node, t.node_id)
    async with locks.tenant_lock(tenant_id):
        await TenantProvisioner(db).deprovision(t, node, final_backup=final_backup)
    audit(db, f"api:{key.name}", "tenant.delete", tenant_id, {"final_backup": final_backup})
    return {"status": "deleted", "tenant": tenant_id}


@router.patch("/{tenant_id}/resources")
async def scale_tenant(
    tenant_id: str,
    spec: TenantScale,
    db: Session = Depends(get_db),
    key: ApiKey = Depends(require_permission("tenants:resources")),
) -> dict:
    enforce_tenant_ownership(key, tenant_id)
    if key.scope == "ai_agent":
        t = get_tenant_or_404(db, tenant_id)
        enforce_ai_ceilings(
            key,
            spec.cpu_quota_percent or t.cpu_quota_percent,
            spec.memory_max_mb or t.memory_max_mb,
            spec.disk_quota_gb or t.disk_quota_gb,
        )
    t = get_tenant_or_404(db, tenant_id)
    node = db.get(Node, t.node_id)
    async with locks.tenant_lock(tenant_id):
        t = await ResourceScaler(db).scale(
            t,
            node,
            spec.cpu_quota_percent,
            spec.memory_max_mb,
            spec.disk_quota_gb,
            spec.io_weight,
            spec.tasks_max,
        )
    audit(db, f"api:{key.name}", "tenant.scale", tenant_id, spec.model_dump())
    return {
        "slug": t.slug,
        "cpu_quota_percent": t.cpu_quota_percent,
        "memory_max_mb": t.memory_max_mb,
        "disk_quota_gb": t.disk_quota_gb,
    }


@router.post("/{tenant_id}/suspend")
async def suspend_tenant(
    tenant_id: str,
    body: SuspendRequest,
    db: Session = Depends(get_db),
    key: ApiKey = Depends(require_permission("tenants:suspend")),
) -> dict:
    enforce_tenant_ownership(key, tenant_id)
    t = get_tenant_or_404(db, tenant_id)
    async with locks.tenant_lock(tenant_id):
        caddy = CaddyClient()
        await caddy.suspend_tenant_route(t.slug, t.default_subdomain)
        await TenantProvisioner(db, caddy=caddy).executor.execute(
            db.get(Node, t.node_id), "stop-pod", str(t.uid), get_settings().tenants_root
        )
        t.status = "suspended"
        db.commit()
    audit(db, f"api:{key.name}", "tenant.suspend", tenant_id, {"reason": body.reason})
    return {"slug": tenant_id, "status": "suspended"}


@router.post("/{tenant_id}/unsuspend")
async def unsuspend_tenant(
    tenant_id: str,
    db: Session = Depends(get_db),
    key: ApiKey = Depends(require_permission("tenants:unsuspend")),
) -> dict:
    enforce_tenant_ownership(key, tenant_id)
    t = get_tenant_or_404(db, tenant_id)
    async with locks.tenant_lock(tenant_id):
        caddy = CaddyClient()
        await caddy.unsuspend_tenant_route(t.slug, t.default_subdomain, t.published_port)
        await TenantProvisioner(db, caddy=caddy).executor.execute(
            db.get(Node, t.node_id), "start-pod", str(t.uid), get_settings().tenants_root
        )
        t.status = "active"
        db.commit()
    audit(db, f"api:{key.name}", "tenant.unsuspend", tenant_id, {})
    return {"slug": tenant_id, "status": "active"}


@router.post("/{tenant_id}/admin-password")
async def change_admin_password(
    tenant_id: str,
    body: PasswordChange,
    db: Session = Depends(get_db),
    key: ApiKey = Depends(require_permission("tenants:admin-password")),
) -> dict:
    enforce_tenant_ownership(key, tenant_id)
    t = get_tenant_or_404(db, tenant_id)
    if not has_capability(t.cms_type, "change_password"):
        raise HTTPException(
            status_code=status.HTTP_501_NOT_IMPLEMENTED,
            detail=(
                f"changement de mot de passe admin non supporté pour {t.cms_type!r} "
                "(capability 'change_password' absente du manifest)"
            ),
        )
    node = db.get(Node, t.node_id)
    r = await TenantProvisioner(db).executor.execute(
        node,
        "change-password",
        str(t.uid),
        t.cms_type,
        body.new_password,
        get_settings().tenants_root,
    )
    if not r.ok:
        raise HTTPException(status.HTTP_502_BAD_GATEWAY, r.stderr.strip())
    audit(
        db,
        f"api:{key.name}",
        "tenant.admin-password",
        tenant_id,
        {"new_password": body.new_password},
    )
    return {"slug": tenant_id, "status": "password_changed"}


@router.get("/{tenant_id}/logs")
async def tenant_logs(
    tenant_id: str,
    lines: int = Query(100, ge=1, le=2000),
    db: Session = Depends(get_db),
    key: ApiKey = Depends(require_permission("tenants:logs")),
) -> dict:
    enforce_tenant_ownership(key, tenant_id)
    t = get_tenant_or_404(db, tenant_id)
    node = db.get(Node, t.node_id)
    r = await TenantProvisioner(db).executor.execute(
        node, "read-logs", str(t.uid), str(lines), get_settings().tenants_root
    )
    if not r.ok:
        raise HTTPException(status.HTTP_502_BAD_GATEWAY, r.stderr.strip())
    return {"tenant": tenant_id, "lines": r.stdout.splitlines()}


@router.get("/{tenant_id}/metrics")
async def tenant_metrics(
    tenant_id: str,
    db: Session = Depends(get_db),
    key: ApiKey = Depends(require_permission("tenants:metrics")),
) -> dict:
    enforce_tenant_ownership(key, tenant_id)
    t = get_tenant_or_404(db, tenant_id)
    return await ResourceScaler(db).metrics(t, db.get(Node, t.node_id))


@router.post("/{tenant_id}/backups", status_code=status.HTTP_202_ACCEPTED)
async def tenant_backup(
    tenant_id: str,
    background: BackgroundTasks,
    async_: bool = Query(True, alias="async"),
    db: Session = Depends(get_db),
    key: ApiKey = Depends(require_permission("tenants:backups")),
) -> dict:
    enforce_tenant_ownership(key, tenant_id)
    t = get_tenant_or_404(db, tenant_id)
    mgr = BackupManager(db)
    job = mgr._job("backup", t, f"api:{key.name}")
    if async_:

        async def _run() -> None:
            with suppress(Exception):
                await mgr.trigger_backup(t, db.get(Node, t.node_id), f"api:{key.name}", job)

        background.add_task(_run)
        return {"job_id": job.id, "status": "accepted"}
    record = await mgr.trigger_backup(t, db.get(Node, t.node_id), f"api:{key.name}", job)
    return {"backup_id": record.id, "snapshot_id": record.snapshot_id, "status": record.status}


@router.get("/{tenant_id}/backups")
async def list_backups(
    tenant_id: str,
    db: Session = Depends(get_db),
    key: ApiKey = Depends(require_permission("tenants:backups")),
) -> list[dict]:
    enforce_tenant_ownership(key, tenant_id)
    t = get_tenant_or_404(db, tenant_id)
    return [
        {
            "id": b.id,
            "snapshot_id": b.snapshot_id,
            "size_bytes": b.size_bytes,
            "status": b.status,
            "triggered_by": b.triggered_by,
            "created_at": b.created_at.isoformat(),
        }
        for b in BackupManager(db).list_backups(t)
    ]
