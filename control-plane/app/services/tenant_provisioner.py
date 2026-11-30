"""Provisioning transactionnel d'un tenant en 10 étapes avec rollback inverse.

Séquence : validation -> allocation UID/port (transaction DB) -> helper
privilégié (user, subvolume Btrfs, quota, cgroups, linger) -> rendu Quadlets
Jinja2 + secrets -> attente bus systemd --user + start pod -> init CMS ->
vérification DNS -> route Caddy -> domaine par défaut + clé client.
En cas d'échec à l'étape k : rollback k-1 -> 1 et statut `error`."""

import json
import os
import secrets

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.config import get_settings
from app.models import AuditLog, Domain, Job, Tenant, redact_sensitive, utcnow
from app.schemas import TenantCreate
from app.services.caddy_client import CaddyClient
from app.services.cms_templates import load_manifest, render_quadlets
from app.services.node_executor import NodeExecutor

STEPS = [
    "validate",
    "allocate",
    "system_user",
    "subvolume_quota",
    "cgroups",
    "quadlets_secrets",
    "start_pod",
    "init_cms",
    "dns_caddy",
    "finalize",
]


class ProvisioningError(Exception):
    def __init__(self, step: str, message: str) -> None:
        super().__init__(f"[{step}] {message}")
        self.step = step
        self.message = message


class TenantProvisioner:
    def __init__(
        self, db: Session, executor: NodeExecutor | None = None, caddy: CaddyClient | None = None
    ) -> None:
        self.db = db
        self.executor = executor or NodeExecutor()
        self.caddy = caddy or CaddyClient()
        self.settings = get_settings()

    def _job(self, job_type: str, tenant_slug: str | None) -> Job:
        job = Job(
            id=secrets.token_hex(16),
            job_type=job_type,
            tenant_id=tenant_slug,
            status="running",
            progress_step=STEPS[0],
        )
        self.db.add(job)
        self.db.commit()
        return job

    def _progress(self, job: Job, step: str) -> None:
        job.progress_step = step
        self.db.commit()

    def _allocate(self, slug: str, node_id: int, spec: TenantCreate) -> Tenant:
        """Allocation transactionnelle d'un UID >= base et d'un port libre (monotone)."""
        used_uids = {r[0] for r in self.db.execute(select(Tenant.uid)).all()}
        uid = self.settings.tenant_uid_base
        while uid in used_uids:
            uid += 1
        used_ports = {r[0] for r in self.db.execute(select(Tenant.published_port)).all()}
        port = self.settings.tenant_port_range_start
        while port in used_ports or port > self.settings.tenant_port_range_end:
            port += 1
            if port > self.settings.tenant_port_range_end:
                raise ProvisioningError("allocate", "plage de ports épuisée")
        tenant = Tenant(
            slug=slug,
            node_id=node_id,
            uid=uid,
            cms_type=spec.cms_type,
            status="provisioning",
            default_subdomain=f"{slug}.{self.settings.root_domain}",
            published_port=port,
            cpu_quota_percent=spec.cpu_quota_percent,
            memory_max_mb=spec.memory_max_mb,
            disk_quota_gb=spec.disk_quota_gb,
            io_weight=spec.io_weight,
            tasks_max=spec.tasks_max,
        )
        self.db.add(tenant)
        self.db.commit()
        return tenant

    def render_quadlets(
        self, tenant: Tenant, db_password: str, admin_password: str
    ) -> dict[str, str]:
        manifest = load_manifest(tenant.cms_type)
        ctx = {
            "tenant": tenant,
            "uid": tenant.uid,
            "slug": tenant.slug,
            "port": tenant.published_port,
            "root_domain": self.settings.root_domain,
            "db_password": db_password,
            "admin_password": admin_password,
            **manifest,
        }
        return render_quadlets(tenant.cms_type, ctx)

    async def provision(self, spec: TenantCreate, node, job: Job | None = None) -> Tenant:
        slug = spec.slug
        job = job or self._job("provision", slug)
        done: list[str] = []
        tenant: Tenant | None = None
        try:
            self._progress(job, "validate")
            existing = self.db.get(Tenant, slug)
            if existing is not None:
                raise ProvisioningError("validate", f"slug déjà existant : {slug}")

            self._progress(job, "allocate")
            tenant = self._allocate(slug, node.id, spec)
            job.tenant_id = slug  # renseigné après création du tenant (FK)
            self.db.commit()
            done.append("allocate")

            self._progress(job, "system_user")
            r = await self.executor.execute(
                node, "create-user", str(tenant.uid), slug, self.settings.tenants_root
            )
            if not r.ok:
                raise ProvisioningError("system_user", r.stderr.strip())
            done.append("system_user")

            self._progress(job, "subvolume_quota")
            r = await self.executor.execute(
                node, "create-subvolume", str(tenant.uid), self.settings.tenants_root
            )
            if not r.ok:
                raise ProvisioningError("subvolume_quota", r.stderr.strip())
            r = await self.executor.execute(
                node,
                "set-btrfs-quota",
                str(tenant.uid),
                str(spec.disk_quota_gb),
                self.settings.tenants_root,
            )
            if not r.ok:
                raise ProvisioningError("subvolume_quota", r.stderr.strip())
            done.append("subvolume_quota")

            self._progress(job, "cgroups")
            r = await self.executor.execute(
                node,
                "set-cgroups",
                str(tenant.uid),
                str(spec.cpu_quota_percent),
                str(spec.memory_max_mb),
                str(spec.io_weight),
                str(spec.tasks_max),
            )
            if not r.ok:
                raise ProvisioningError("cgroups", r.stderr.strip())
            done.append("cgroups")

            self._progress(job, "quadlets_secrets")
            db_password = secrets.token_urlsafe(24)
            admin_password = secrets.token_urlsafe(24)
            quadlets = self.render_quadlets(tenant, db_password, admin_password)
            r = await self.executor.execute(
                node,
                "write-quadlets",
                str(tenant.uid),
                json.dumps(quadlets),
                self.settings.tenants_root,
            )
            if not r.ok:
                raise ProvisioningError("quadlets_secrets", r.stderr.strip())
            r = await self.executor.execute(
                node,
                "write-secret",
                str(tenant.uid),
                "DB_PASSWORD",
                db_password,
                self.settings.tenants_root,
            )
            if not r.ok:
                raise ProvisioningError("quadlets_secrets", r.stderr.strip())
            r = await self.executor.execute(
                node,
                "write-secret",
                str(tenant.uid),
                "ADMIN_PASSWORD",
                admin_password,
                self.settings.tenants_root,
            )
            if not r.ok:
                raise ProvisioningError("quadlets_secrets", r.stderr.strip())
            done.append("quadlets_secrets")

            self._progress(job, "start_pod")
            r = await self.executor.execute(
                node, "start-pod", str(tenant.uid), self.settings.tenants_root
            )
            if not r.ok:
                raise ProvisioningError("start_pod", r.stderr.strip())
            done.append("start_pod")

            self._progress(job, "init_cms")
            r = await self.executor.execute(
                node,
                "init-cms",
                str(tenant.uid),
                tenant.cms_type,
                slug,
                self.settings.root_domain,
                admin_password,
                self.settings.tenants_root,
            )
            if not r.ok:
                raise ProvisioningError("init_cms", r.stderr.strip())
            done.append("init_cms")

            self._progress(job, "dns_caddy")
            hostname = tenant.default_subdomain
            await self.caddy.add_tenant_route(slug, hostname, tenant.published_port)
            self.db.add(
                Domain(
                    tenant_id=slug,
                    hostname=hostname,
                    is_primary=True,
                    dns_verified=True,
                    caddy_route_injected=True,
                )
            )
            self.db.commit()
            done.append("dns_caddy")

            self._progress(job, "finalize")
            tenant.status = "active"
            self.db.add(
                AuditLog(
                    actor="control-plane",
                    action="tenant.provision",
                    tenant_id=slug,
                    detail_json=json.dumps(
                        redact_sensitive(
                            {
                                "cms_type": tenant.cms_type,
                                "uid": tenant.uid,
                                "port": tenant.published_port,
                                "admin_password": admin_password,
                            }
                        )
                    ),
                )
            )
            job.status = "done"
            job.result_json = json.dumps(
                {
                    "tenant": slug,
                    "uid": tenant.uid,
                    "port": tenant.published_port,
                    "admin_username": tenant.admin_username,
                }
            )
            job.finished_at = utcnow()
            self.db.commit()
            return tenant
        except Exception as exc:  # noqa: BLE001
            await self._rollback(node, tenant, done)
            if tenant is not None:
                tenant.status = "error"
            job.status = "error"
            job.error_message = str(exc)
            job.finished_at = utcnow()
            self.db.commit()
            raise

    async def _rollback(self, node, tenant: Tenant | None, done: list[str]) -> None:
        """Rollback inverse des étapes effectuées (k-1 -> 1)."""
        if tenant is None:
            return
        steps = list(reversed(done))
        for step in steps:
            try:
                if step == "dns_caddy":
                    await self.caddy.remove_tenant_route(tenant.slug)
                    self.db.query(Domain).filter(Domain.tenant_id == tenant.slug).delete()
                elif step == "start_pod":
                    await self.executor.execute(
                        node, "stop-pod", str(tenant.uid), self.settings.tenants_root
                    )
                elif step == "quadlets_secrets":
                    await self.executor.execute(
                        node, "delete-quadlets", str(tenant.uid), self.settings.tenants_root
                    )
                elif step == "cgroups":
                    await self.executor.execute(
                        node, "set-cgroups", str(tenant.uid), "0", "0", "10", "64"
                    )
                elif step == "subvolume_quota":
                    await self.executor.execute(
                        node, "delete-subvolume", str(tenant.uid), self.settings.tenants_root
                    )
                elif step == "system_user":
                    await self.executor.execute(
                        node, "delete-user", str(tenant.uid), self.settings.tenants_root
                    )
                self.db.commit()
            except Exception:  # noqa: BLE001
                continue
        self.db.delete(tenant)
        self.db.commit()

    async def suspend(self, tenant: Tenant, node) -> None:
        """Suspension : route Caddy 503 (page suspended.html) + arrêt du pod."""
        await self.caddy.suspend_tenant_route(tenant.slug, tenant.default_subdomain)
        await self.executor.execute(node, "stop-pod", str(tenant.uid), self.settings.tenants_root)
        tenant.status = "suspended"
        self.db.commit()

    async def unsuspend(self, tenant: Tenant, node) -> None:
        """Réactivation : route Caddy active + redémarrage du pod."""
        await self.caddy.unsuspend_tenant_route(
            tenant.slug, tenant.default_subdomain, tenant.published_port
        )
        await self.executor.execute(node, "start-pod", str(tenant.uid), self.settings.tenants_root)
        tenant.status = "active"
        self.db.commit()

    async def deprovision(self, tenant: Tenant, node, final_backup: bool = True) -> None:
        """Suppression définitive (jamais exposée au scope ai_agent)."""
        await self.caddy.remove_tenant_route(tenant.slug)
        await self.executor.execute(node, "stop-pod", str(tenant.uid), self.settings.tenants_root)
        if final_backup:
            dump_script = os.path.join(
                self.settings.templates_dir, "..", "scripts/backup/pre-backup-dump.sh"
            )
            await self.executor.run_script(node, dump_script, "--tenant", f"tenant_{tenant.uid}")
        root = self.settings.tenants_root
        await self.executor.execute(node, "delete-quadlets", str(tenant.uid), root)
        await self.executor.execute(node, "delete-subvolume", str(tenant.uid), root)
        await self.executor.execute(node, "delete-user", str(tenant.uid), root)
        self.db.delete(tenant)
        self.db.commit()
