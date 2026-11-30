"""Serveur MCP de pilotage IA (scope ai_agent, clé dédiée).

Aucun outil shell n'est exposé : tout passe par l'API du Control Plane.
Aucun outil `delete_tenant` n'existe. Les plafonds AI_MAX_* sont vérifiés
côté MCP (défense en profondeur avec le Control Plane).
Transports : stdio (local/SSH) et HTTP sur 127.0.0.1:8001 (WireGuard/SSH).
"""

import argparse
import os
from typing import Any

import httpx
from fastmcp import FastMCP

CONTROL_PLANE_URL = os.environ.get("CONTROL_PLANE_URL", "http://127.0.0.1:8000").rstrip("/")
API_KEY_FILE = os.environ.get("MCP_API_KEY_FILE", "/etc/cms-platform/mcp-api-key")
AI_MAX_CPU_PERCENT = int(os.environ.get("AI_MAX_CPU_PERCENT", "200"))
AI_MAX_MEMORY_MB = int(os.environ.get("AI_MAX_MEMORY_MB", "4096"))
AI_MAX_DISK_GB = int(os.environ.get("AI_MAX_DISK_GB", "50"))

mcp = FastMCP("cms-host-platform")


def _api_key() -> str:
    with open(API_KEY_FILE, encoding="utf-8") as fh:
        return fh.read().strip()


def _request(method: str, path: str, **kwargs: Any) -> Any:
    with httpx.Client(
        base_url=CONTROL_PLANE_URL,
        headers={"Authorization": f"Bearer {_api_key()}"},
        timeout=60.0,
    ) as client:
        resp = client.request(method, f"/api/v1{path}", **kwargs)
        resp.raise_for_status()
        return resp.json()


def _check_ceilings(cpu: int, memory_mb: int, disk_gb: int) -> None:
    """Plafonds AI côté MCP (le Control Plane les réapplique aussi)."""
    if cpu > AI_MAX_CPU_PERCENT:
        raise ValueError(f"cpu_quota_percent {cpu} > AI_MAX_CPU_PERCENT={AI_MAX_CPU_PERCENT}")
    if memory_mb > AI_MAX_MEMORY_MB:
        raise ValueError(f"memory_max_mb {memory_mb} > AI_MAX_MEMORY_MB={AI_MAX_MEMORY_MB}")
    if disk_gb > AI_MAX_DISK_GB:
        raise ValueError(f"disk_quota_gb {disk_gb} > AI_MAX_DISK_GB={AI_MAX_DISK_GB}")


@mcp.tool()
def list_tenants(status: str | None = None) -> list[dict]:
    """Liste les tenants (filtre optionnel par statut)."""
    params = {"status": status} if status else {}
    return _request("GET", "/tenants", params=params)


@mcp.tool()
def get_tenant_metrics(tenant_id: str, include_logs: bool = True, log_lines: int = 50) -> dict:
    """Métriques temps réel d'un tenant (CPU/RAM/disque/conteneurs) et logs récents."""
    out = _request("GET", f"/tenants/{tenant_id}/metrics")
    if include_logs:
        out["logs"] = _request("GET", f"/tenants/{tenant_id}/logs", params={"lines": log_lines})
    return out


@mcp.tool()
def provision_cms_tenant(
    slug: str, cms_type: str, cpu_percent: int, memory_mb: int, disk_gb: int
) -> dict:
    """Provisione un nouveau tenant CMS (asynchrone, suivre via get_job_status)."""
    _check_ceilings(cpu_percent, memory_mb, disk_gb)
    return _request(
        "POST",
        "/tenants",
        params={"async": "true"},
        json={
            "slug": slug,
            "cms_type": cms_type,
            "cpu_quota_percent": cpu_percent,
            "memory_max_mb": memory_mb,
            "disk_quota_gb": disk_gb,
        },
    )


@mcp.tool()
def scale_tenant_resources(
    tenant_id: str,
    cpu_percent: int | None = None,
    memory_mb: int | None = None,
    disk_gb: int | None = None,
) -> dict:
    """Scaling à chaud (CPU/RAM/disque) sans coupure du CMS."""
    payload = {
        k: v
        for k, v in {
            "cpu_quota_percent": cpu_percent,
            "memory_max_mb": memory_mb,
            "disk_quota_gb": disk_gb,
        }.items()
        if v is not None
    }
    if payload.get("cpu_quota_percent") is not None:
        _check_ceilings(
            payload["cpu_quota_percent"],
            payload.get("memory_mb", AI_MAX_MEMORY_MB),
            payload.get("disk_gb", AI_MAX_DISK_GB),
        )
    return _request("PATCH", f"/tenants/{tenant_id}/resources", json=payload)


@mcp.tool()
def attach_custom_domain(tenant_id: str, hostname: str, set_as_primary: bool = False) -> dict:
    """Attache un domaine personnalisé (vérification DNS puis route Caddy)."""
    return _request(
        "POST",
        f"/tenants/{tenant_id}/domains",
        json={"hostname": hostname, "set_as_primary": set_as_primary},
    )


@mcp.tool()
def trigger_tenant_backup(tenant_id: str) -> dict:
    """Déclenche une sauvegarde chiffrée (Restic) du tenant (asynchrone)."""
    return _request("POST", f"/tenants/{tenant_id}/backups", params={"async": "true"})


@mcp.tool()
def list_tenant_backups(tenant_id: str) -> list[dict]:
    """Historique des snapshots de sauvegarde d'un tenant."""
    return _request("GET", f"/tenants/{tenant_id}/backups")


@mcp.tool()
def suspend_tenant(tenant_id: str, reason: str) -> dict:
    """Suspend un tenant (HTTP 503 + conteneurs arrêtés). Jamais de suppression."""
    return _request("POST", f"/tenants/{tenant_id}/suspend", json={"reason": reason})


@mcp.tool()
def unsuspend_tenant(tenant_id: str) -> dict:
    """Réactive un tenant suspendu (HTTP 200)."""
    return _request("POST", f"/tenants/{tenant_id}/unsuspend")


@mcp.tool()
def get_job_status(job_id: str) -> dict:
    """Statut d'une tâche longue (provisioning, backup, restore)."""
    return _request("GET", f"/jobs/{job_id}")


def main() -> None:
    parser = argparse.ArgumentParser(description="CMS Host Platform MCP server")
    parser.add_argument("--transport", choices=["stdio", "http"], default="stdio")
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=8001)
    args = parser.parse_args()
    if args.transport == "http":
        mcp.run(transport="http", host=args.host, port=args.port)
    else:
        mcp.run(transport="stdio")


if __name__ == "__main__":
    main()
