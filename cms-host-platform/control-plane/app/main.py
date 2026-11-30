"""Point d'entrée FastAPI du Control Plane.

Au démarrage : enregistrement automatique du nœud local et réconciliation
des routes Caddy (sync_caddy_routes) pour compenser toute dérive malgré
`--resume`."""

from contextlib import asynccontextmanager

from fastapi import FastAPI
from sqlalchemy import select

from app import models  # noqa: F401  (enregistre les modèles sur Base.metadata)
from app.config import get_settings
from app.database import SessionLocal, engine  # noqa: F401  (crée le moteur + pragmas WAL)
from app.models import Node
from app.routers import api_keys, domains, jobs, nodes, templates, tenants
from app.services.caddy_client import CaddyClient


@asynccontextmanager
async def lifespan(_app: FastAPI):
    settings = get_settings()
    db = SessionLocal()
    try:
        local = db.execute(select(Node).where(Node.is_local.is_(True))).scalars().first()
        if local is None:
            local = Node(
                hostname=settings.node_hostname,
                public_ip=settings.node_public_ip or "127.0.0.1",
                is_local=True,
            )
            db.add(local)
            db.commit()
        try:
            synced = await CaddyClient().sync_caddy_routes(db)
            print(f"[control-plane] sync_caddy_routes: {synced}")
        except Exception as exc:  # noqa: BLE001
            print(f"[control-plane] sync_caddy_routes en échec (Caddy indisponible ?): {exc}")
    finally:
        db.close()
    yield


app = FastAPI(
    title="CMS Host Platform — Control Plane",
    version="0.1.0",
    description="API d'orchestration multi-tenant (Fedora / Rootless Podman / Caddy JSON).",
    lifespan=lifespan,
)

for router in (
    tenants.router,
    domains.router,
    jobs.router,
    nodes.router,
    templates.router,
    api_keys.router,
    api_keys.audit_router,
):
    app.include_router(router, prefix="/api/v1")


@app.get("/health")
async def health() -> dict:
    return {"status": "ok", "service": "cms-control-plane"}
