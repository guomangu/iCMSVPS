"""Routeur /api-keys (scope admin) et /audit-logs : gestion des clés et audit."""

import json

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.auth import audit, generate_api_key, require_permission, require_scope
from app.database import get_db
from app.models import ApiKey, AuditLog
from app.schemas import ApiKeyCreate, ApiKeyOut

router = APIRouter(prefix="/api-keys", tags=["api-keys"])
audit_router = APIRouter(prefix="/audit-logs", tags=["audit"])


def _to_out(k: ApiKey) -> ApiKeyOut:
    return ApiKeyOut(
        id=k.id,
        name=k.name,
        key_prefix=k.key_prefix,
        scope=k.scope,
        allowed_tenant_id=k.allowed_tenant_id,
        is_active=k.is_active,
        created_at=k.created_at.isoformat(),
        last_used_at=k.last_used_at.isoformat() if k.last_used_at else None,
    )


@router.post("", status_code=201)
async def create_api_key(
    body: ApiKeyCreate,
    db: Session = Depends(get_db),
    key: ApiKey = Depends(require_scope("admin")),
) -> dict:
    raw, prefix, hashed = generate_api_key()
    record = ApiKey(
        name=body.name,
        key_prefix=prefix,
        key_hash=hashed,
        scope=body.scope,
        allowed_tenant_id=body.allowed_tenant_id if body.scope == "client" else None,
    )
    db.add(record)
    db.commit()
    audit(
        db,
        f"api:{key.name}",
        "api-key.create",
        body.allowed_tenant_id,
        {"name": body.name, "scope": body.scope},
    )
    out = _to_out(record).model_dump()
    out["key"] = raw
    return out


@router.get("", response_model=list[ApiKeyOut])
async def list_api_keys(
    db: Session = Depends(get_db), key: ApiKey = Depends(require_scope("admin"))
) -> list[ApiKeyOut]:
    return [_to_out(k) for k in db.execute(select(ApiKey)).scalars().all()]


@router.patch("/{key_id}")
async def update_api_key(
    key_id: int,
    is_active: bool,
    db: Session = Depends(get_db),
    key: ApiKey = Depends(require_scope("admin")),
) -> ApiKeyOut:
    record = db.get(ApiKey, key_id)
    if record is None:
        raise HTTPException(status_code=404, detail="clé introuvable")
    record.is_active = is_active
    db.commit()
    audit(db, f"api:{key.name}", "api-key.update", None, {"id": key_id, "is_active": is_active})
    return _to_out(record)


@router.delete("/{key_id}")
async def delete_api_key(
    key_id: int,
    db: Session = Depends(get_db),
    key: ApiKey = Depends(require_scope("admin")),
) -> dict:
    record = db.get(ApiKey, key_id)
    if record is None:
        raise HTTPException(status_code=404, detail="clé introuvable")
    db.delete(record)
    db.commit()
    audit(db, f"api:{key.name}", "api-key.delete", None, {"id": key_id})
    return {"status": "deleted"}


@audit_router.get("")
async def list_audit_logs(
    limit: int = 100,
    db: Session = Depends(get_db),
    key: ApiKey = Depends(require_permission("audit:read")),
) -> list[dict]:
    logs = (
        db.execute(select(AuditLog).order_by(AuditLog.id.desc()).limit(min(limit, 1000)))
        .scalars()
        .all()
    )
    return [
        {
            "id": entry.id,
            "actor": entry.actor,
            "action": entry.action,
            "tenant_id": entry.tenant_id,
            "detail": json.loads(entry.detail_json),
            "created_at": entry.created_at.isoformat(),
        }
        for entry in logs
    ]
