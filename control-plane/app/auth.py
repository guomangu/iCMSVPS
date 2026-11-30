"""Authentification Bearer (hash SHA-256, comparaison en temps constant),
matrice de permissions par scope et vérification d'appartenance client."""

import hashlib
import hmac
import secrets
from datetime import UTC, datetime

from fastapi import Depends, HTTPException, Request, status
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.database import get_db
from app.models import ApiKey, AuditLog, Tenant, redact_sensitive

bearer_scheme = HTTPBearer(auto_error=False)

SCOPES = ("admin", "billing", "ai_agent", "client")

# Matrice stricte : scope -> permissions. `tenants:delete` est volontairement
# absent de ai_agent (défense en profondeur, testée en unit).
PERMISSIONS: dict[str, frozenset[str]] = {
    "admin": frozenset(
        {
            "tenants:create",
            "tenants:read",
            "tenants:delete",
            "tenants:suspend",
            "tenants:unsuspend",
            "tenants:resources",
            "tenants:metrics",
            "tenants:logs",
            "tenants:admin-password",
            "tenants:backups",
            "tenants:restore",
            "domains:create",
            "domains:read",
            "domains:delete",
            "jobs:read",
            "nodes:create",
            "nodes:read",
            "templates:read",
            "api-keys:manage",
            "audit:read",
        }
    ),
    "billing": frozenset(
        {
            "tenants:create",
            "tenants:read",
            "tenants:delete",
            "tenants:suspend",
            "tenants:unsuspend",
            "tenants:resources",
            "tenants:admin-password",
            "tenants:backups",
            "tenants:restore",
            "domains:create",
            "domains:read",
            "domains:delete",
            "jobs:read",
            "nodes:read",
            "templates:read",
        }
    ),
    "ai_agent": frozenset(
        {
            "tenants:create",
            "tenants:read",
            "tenants:suspend",
            "tenants:unsuspend",
            "tenants:resources",
            "tenants:metrics",
            "tenants:logs",
            "tenants:backups",
            "domains:create",
            "domains:read",
            "jobs:read",
            "nodes:read",
            "templates:read",
        }
    ),
    "client": frozenset(
        {
            "tenants:read:self",
            "tenants:metrics:self",
            "tenants:logs:self",
            "domains:create:self",
            "domains:read:self",
            "domains:delete:self",
            "tenants:backups:self",
            "jobs:read:self",
        }
    ),
}


def hash_key(raw_key: str) -> str:
    return hashlib.sha256(raw_key.encode("utf-8")).hexdigest()


def generate_api_key(prefix: str = "cms") -> tuple[str, str, str]:
    """Retourne (clé en clair, préfixe, hash). La clé en clair n'est jamais stockée."""
    raw = f"{prefix}_{secrets.token_urlsafe(32)}"
    return raw, raw[:12], hash_key(raw)


def _unauthorized(detail: str) -> HTTPException:
    return HTTPException(
        status_code=status.HTTP_401_UNAUTHORIZED,
        detail=detail,
        headers={"WWW-Authenticate": "Bearer"},
    )


def _forbidden(detail: str) -> HTTPException:
    return HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail=detail)


async def get_current_key(
    request: Request,
    credentials: HTTPAuthorizationCredentials | None = Depends(bearer_scheme),
    db: Session = Depends(get_db),
) -> ApiKey:
    if credentials is None or not credentials.credentials:
        raise _unauthorized("jeton Bearer requis")
    presented_hash = hash_key(credentials.credentials)
    keys = db.execute(select(ApiKey).where(ApiKey.is_active.is_(True))).scalars().all()
    matched: ApiKey | None = None
    for key in keys:
        if hmac.compare_digest(key.key_hash, presented_hash):
            matched = key
            break
    if matched is None:
        raise _unauthorized("jeton invalide")
    matched.last_used_at = datetime.now(UTC)
    db.commit()
    request.state.api_key = matched
    return matched


def require_permission(permission: str):
    """Dépendance FastAPI : exige la permission pour le scope de la clé."""

    async def checker(key: ApiKey = Depends(get_current_key)) -> ApiKey:
        allowed = PERMISSIONS.get(key.scope, frozenset())
        if permission not in allowed and f"{permission}:self" not in allowed:
            raise _forbidden(f"scope '{key.scope}' : permission '{permission}' refusée")
        return key

    return checker


def require_scope(*scopes: str):
    async def checker(key: ApiKey = Depends(get_current_key)) -> ApiKey:
        if key.scope not in scopes:
            raise _forbidden(f"scope requis : {'/'.join(scopes)}")
        return key

    return checker


def enforce_tenant_ownership(key: ApiKey, tenant_id: str) -> None:
    """Une clé `client` ne peut accéder qu'à son propre allowed_tenant_id."""
    if key.scope == "client" and key.allowed_tenant_id != tenant_id:
        raise _forbidden("accès restreint au tenant autorisé pour cette clé client")


def enforce_ai_ceilings(key: ApiKey, cpu: int, memory_mb: int, disk_gb: int) -> None:
    """Défense en profondeur : plafonds AI_MAX_* pour le scope ai_agent."""
    if key.scope != "ai_agent":
        return
    from app.config import get_settings

    s = get_settings()
    if cpu > s.ai_max_cpu_percent:
        raise _forbidden(f"AI_MAX_CPU_PERCENT={s.ai_max_cpu_percent} dépassé")
    if memory_mb > s.ai_max_memory_mb:
        raise _forbidden(f"AI_MAX_MEMORY_MB={s.ai_max_memory_mb} dépassé")
    if disk_gb > s.ai_max_disk_gb:
        raise _forbidden(f"AI_MAX_DISK_GB={s.ai_max_disk_gb} dépassé")


def audit(db: Session, actor: str, action: str, tenant_id: str | None, detail: dict) -> None:
    db.add(
        AuditLog(
            actor=actor,
            action=action,
            tenant_id=tenant_id,
            detail_json=__import__("json").dumps(redact_sensitive(detail)),
        )
    )
    db.commit()


def get_tenant_or_404(db: Session, tenant_id: str) -> Tenant:
    tenant = db.get(Tenant, tenant_id)
    if tenant is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="tenant introuvable")
    return tenant
