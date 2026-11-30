"""Routeur /tenants/{id}/domains : attache un domaine personnalisé après
vérification DNS (résolveurs publics) puis injection de la route Caddy."""

from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.auth import audit, enforce_tenant_ownership, get_tenant_or_404, require_permission
from app.config import get_settings
from app.database import get_db
from app.models import ApiKey, Domain, Node
from app.schemas import DomainCreate
from app.services.caddy_client import CaddyClient
from app.services.dns_providers import get_dns_provider
from app.services.dns_verifier import DnsVerifier

router = APIRouter(prefix="/tenants/{tenant_id}/domains", tags=["domains"])


@router.post("", status_code=status.HTTP_201_CREATED)
async def attach_domain(
    tenant_id: str,
    body: DomainCreate,
    db: Session = Depends(get_db),
    key: ApiKey = Depends(require_permission("domains:create")),
) -> dict:
    enforce_tenant_ownership(key, tenant_id)
    t = get_tenant_or_404(db, tenant_id)
    settings = get_settings()
    hostname = body.hostname

    verifier = DnsVerifier()
    node = db.get(Node, t.node_id)
    node_ip = node.public_ip if node else settings.node_public_ip
    ok = await verifier.verify_for_node(hostname, node_ip)
    if not ok:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=(
                f"DNS non propagé : aucun A vers {node_ip} "
                f"ni CNAME vers {t.default_subdomain} (résolveurs {verifier.resolvers})"
            ),
        )

    existing = db.execute(select(Domain).where(Domain.hostname == hostname)).scalars().first()
    if existing:
        raise HTTPException(status.HTTP_409_CONFLICT, "domaine déjà attaché")

    caddy = CaddyClient()
    await caddy.add_tenant_route(t.slug, hostname, t.published_port)
    if body.set_as_primary:
        db.execute(
            Domain.__table__.update().where(Domain.tenant_id == tenant_id).values(is_primary=False)
        )
    domain = Domain(
        tenant_id=tenant_id,
        hostname=hostname,
        is_primary=body.set_as_primary,
        dns_verified=True,
        caddy_route_injected=True,
    )
    db.add(domain)
    db.commit()
    audit(
        db,
        f"api:{key.name}",
        "domain.attach",
        tenant_id,
        {"hostname": hostname, "set_as_primary": body.set_as_primary},
    )
    return {
        "hostname": hostname,
        "dns_verified": True,
        "caddy_route_injected": True,
        "is_primary": body.set_as_primary,
    }


@router.get("")
async def list_domains(
    tenant_id: str,
    db: Session = Depends(get_db),
    key: ApiKey = Depends(require_permission("domains:read")),
) -> list[dict]:
    enforce_tenant_ownership(key, tenant_id)
    get_tenant_or_404(db, tenant_id)
    domains = db.execute(select(Domain).where(Domain.tenant_id == tenant_id)).scalars().all()
    return [
        {
            "id": d.id,
            "hostname": d.hostname,
            "is_primary": d.is_primary,
            "dns_verified": d.dns_verified,
            "caddy_route_injected": d.caddy_route_injected,
        }
        for d in domains
    ]


@router.delete("/{domain_id}")
async def detach_domain(
    tenant_id: str,
    domain_id: int,
    db: Session = Depends(get_db),
    key: ApiKey = Depends(require_permission("domains:delete")),
) -> dict:
    enforce_tenant_ownership(key, tenant_id)
    get_tenant_or_404(db, tenant_id)
    domain = db.get(Domain, domain_id)
    if domain is None or domain.tenant_id != tenant_id:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "domaine introuvable")
    if domain.is_primary:
        raise HTTPException(status.HTTP_409_CONFLICT, "impossible de supprimer le domaine primaire")
    caddy = CaddyClient()
    await caddy.delete_route(f"tenant_route_{tenant_id}_{domain.hostname}")
    db.delete(domain)
    db.commit()
    audit(db, f"api:{key.name}", "domain.detach", tenant_id, {"hostname": domain.hostname})
    return {"status": "detached", "hostname": domain.hostname}


@router.post("/{domain_id}/verify")
async def verify_domain(
    tenant_id: str,
    domain_id: int,
    db: Session = Depends(get_db),
    key: ApiKey = Depends(require_permission("domains:read")),
) -> dict:
    enforce_tenant_ownership(key, tenant_id)
    t = get_tenant_or_404(db, tenant_id)
    domain = db.get(Domain, domain_id)
    if domain is None or domain.tenant_id != tenant_id:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "domaine introuvable")
    settings = get_settings()
    node = db.get(Node, t.node_id)
    ok = await DnsVerifier().verify_for_node(
        domain.hostname, node.public_ip if node else settings.node_public_ip
    )
    domain.dns_verified = ok
    db.commit()
    return {"hostname": domain.hostname, "dns_verified": ok}


async def create_a_record_for_multinode(hostname: str, ip: str) -> dict:
    """Ajoute un enregistrement A via le fournisseur DNS configuré (multi-nœuds)."""
    return await get_dns_provider().ensure_record(hostname, ip)
