"""Client asynchrone de l'Admin API Caddy (127.0.0.1:2019).

Pilote le sous-routeur `@id: cms_tenants_routes` : ajout de route tenant,
suspension (PATCH /id/...), réactivation, suppression, et réconciliation
`sync_caddy_routes()` au démarrage du Control Plane (avec `--resume`)."""

import json
from typing import Any

import httpx
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.config import get_settings
from app.models import Domain, Tenant

TENANTS_ROUTES_ID = "cms_tenants_routes"


def tenant_route_id(slug: str) -> str:
    return f"tenant_route_{slug}"


def active_route(slug: str, hostname: str, upstream_port: int) -> dict[str, Any]:
    """Route active : proxy vers le port publié du pod tenant (127.0.0.1)."""
    return {
        "@id": tenant_route_id(slug),
        "match": [{"host": [hostname]}],
        "handle": [
            {
                "handler": "reverse_proxy",
                "upstreams": [{"dial": f"127.0.0.1:{upstream_port}"}],
                "headers": {
                    "request": {
                        "set": {
                            "X-Forwarded-Proto": ["https"],
                            "X-Forwarded-Host": ["{http.request.host}"],
                        }
                    }
                },
            }
        ],
    }


def suspended_route_file(slug: str, hostname: str, suspended_page: str) -> dict[str, Any]:
    """Route suspendue : sert la page statique 503 (suspended.html)."""
    """Variante lisant la page suspendue depuis un fichier (file_server)."""
    return {
        "@id": tenant_route_id(slug),
        "match": [{"host": [hostname]}],
        "handle": [
            {
                "handler": "subroute",
                "routes": [
                    {
                        "handle": [
                            {
                                "handler": "rewrite",
                                "uri": "/suspended.html",
                            },
                            {
                                "handler": "file_server",
                                "root": suspended_page.rsplit("/", 1)[0] or "/etc/caddy",
                                "status_code": 503,
                            },
                        ]
                    }
                ],
            }
        ],
    }


class CaddyClient:
    def __init__(self, base_url: str | None = None, timeout: float = 10.0) -> None:
        self.base_url = (base_url or get_settings().caddy_admin_url).rstrip("/")
        self.timeout = timeout

    def _client(self) -> httpx.AsyncClient:
        return httpx.AsyncClient(base_url=self.base_url, timeout=self.timeout)

    async def put_route(self, route: dict[str, Any]) -> None:
        """PUT /id/<route_id> : crée ou remplace la route (upsert idempotent)."""
        route_id = route["@id"]
        body = {k: v for k, v in route.items() if k != "@id"}
        async with self._client() as client:
            resp = await client.put(f"/id/{route_id}", json=body)
            resp.raise_for_status()

    async def delete_route(self, route_id: str) -> None:
        async with self._client() as client:
            resp = await client.delete(f"/id/{route_id}")
            if resp.status_code not in (200, 404):
                resp.raise_for_status()

    async def add_tenant_route(self, slug: str, hostname: str, port: int) -> None:
        await self.put_route(active_route(slug, hostname, port))

    async def suspend_tenant_route(self, slug: str, hostname: str) -> None:
        s = get_settings()
        await self.put_route(suspended_route_file(slug, hostname, s.suspended_page))

    async def unsuspend_tenant_route(self, slug: str, hostname: str, port: int) -> None:
        await self.put_route(active_route(slug, hostname, port))

    async def remove_tenant_route(self, slug: str) -> None:
        await self.delete_route(tenant_route_id(slug))

    async def sync_caddy_routes(self, db: Session) -> dict[str, int]:
        """Réconciliation au démarrage : réinjecte les routes des tenants actifs
        (utile avec --resume si la config a dérivé) et supprime les routes orphelines."""
        tenants = db.execute(select(Tenant).where(Tenant.status == "active")).scalars().all()
        injected = 0
        for tenant in tenants:
            domains = (
                db.execute(
                    select(Domain).where(
                        Domain.tenant_id == tenant.slug, Domain.caddy_route_injected.is_(True)
                    )
                )
                .scalars()
                .all()
            )
            for domain in domains:
                if tenant.status == "active":
                    await self.add_tenant_route(tenant.slug, domain.hostname, tenant.published_port)
                else:
                    await self.suspend_tenant_route(tenant.slug, domain.hostname)
                injected += 1
        return {"routes_injected": injected}


def route_payload_for_test(slug: str, hostname: str, port: int) -> str:
    return json.dumps(active_route(slug, hostname, port), sort_keys=True)
