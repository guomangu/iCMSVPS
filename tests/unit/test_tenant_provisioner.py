"""Provisioner : création complète, rollback sur échec intermédiaire, suppression."""

import asyncio
import json

import pytest

from app.models import Domain, Job, Tenant
from app.schemas import TenantCreate
from app.services.node_executor import ExecResult
from app.services.tenant_provisioner import TenantProvisioner


class FakeExecutor:
    def __init__(self, fail_at: str | None = None):
        self.calls: list[tuple] = []
        self.fail_at = fail_at

    async def execute(self, node, *args):
        self.calls.append(args)
        if self.fail_at and args[0] == self.fail_at:
            return ExecResult(1, "", f"échec simulé à {self.fail_at}")
        return ExecResult(0, "{}", "")

    async def run_script(self, node, script, *args):
        self.calls.append(("script", script, *args))
        return ExecResult(0, "snap123\n", "")


class FakeCaddy:
    def __init__(self):
        self.routes: list[tuple] = []
        self.removed: list[str] = []

    async def add_tenant_route(self, slug, hostname, port):
        self.routes.append((slug, hostname, port))

    async def suspend_tenant_route(self, slug, hostname):
        self.routes.append(("suspended", slug, hostname))

    async def unsuspend_tenant_route(self, slug, hostname, port):
        self.routes.append(("active", slug, hostname, port))

    async def remove_tenant_route(self, slug):
        self.removed.append(slug)


def _spec(**overrides):
    base = {
        "slug": "shop9",
        "cms_type": "wordpress",
        "cpu_quota_percent": 100,
        "memory_max_mb": 1024,
        "disk_quota_gb": 10,
    }
    base.update(overrides)
    return TenantCreate(**base)


class TestProvisionSuccess:
    def test_full_provision(self, db_session, local_node):
        ex, caddy = FakeExecutor(), FakeCaddy()
        prov = TenantProvisioner(db_session, executor=ex, caddy=caddy)
        job = Job(id="j1", job_type="provision", tenant_id=None, status="pending")
        db_session.add(job)
        db_session.commit()

        tenant = asyncio.run(prov.provision(_spec(), local_node, job))

        assert tenant.status == "active"
        assert tenant.uid == 10000
        assert tenant.published_port == 20000
        db_session.refresh(job)
        assert job.status == "done"
        # Route Caddy injectée + domaine enregistré
        assert ("shop9", "shop9.example.com", 20000) in caddy.routes
        domain = db_session.query(Domain).filter_by(tenant_id="shop9").one()
        assert domain.hostname == "shop9.example.com" and domain.is_primary
        # Les 10 étapes ont appelé le helper (sous-commandes)
        steps = [c[0] for c in ex.calls]
        for expected in (
            "create-user",
            "create-subvolume",
            "set-btrfs-quota",
            "set-cgroups",
            "write-quadlets",
            "write-secret",
            "start-pod",
            "init-cms",
        ):
            assert expected in steps, f"étape manquante: {expected}"


class TestProvisionRollback:
    def test_failure_at_start_pod_rolls_back(self, db_session, local_node):
        ex, caddy = FakeExecutor(fail_at="start-pod"), FakeCaddy()
        prov = TenantProvisioner(db_session, executor=ex, caddy=caddy)
        job = Job(id="j2", job_type="provision", tenant_id=None, status="pending")
        db_session.add(job)
        db_session.commit()

        with pytest.raises(Exception, match="start-pod"):
            asyncio.run(prov.provision(_spec(), local_node, job))

        # Rollback inverse : start_pod non atteinte, quadlets/cgroups/subvolume/user annulés
        steps = [c[0] for c in ex.calls]
        assert "delete-quadlets" in steps
        assert "delete-subvolume" in steps
        assert "delete-user" in steps
        assert steps.index("delete-quadlets") < steps.index("delete-user")
        # Le tenant est supprimé de la base, le job marqué en erreur
        assert db_session.get(Tenant, "shop9") is None
        db_session.refresh(job)
        assert job.status == "error" and "start-pod" in job.error_message

    def test_duplicate_slug_rejected(self, db_session, local_node, tenant_row):
        ex, caddy = FakeExecutor(), FakeCaddy()
        prov = TenantProvisioner(db_session, executor=ex, caddy=caddy)
        with pytest.raises(Exception, match="déjà existant"):
            asyncio.run(prov.provision(_spec(slug="shop1"), local_node))
        assert ex.calls == []  # aucune action système


class TestDeprovision:
    def test_deprovision_removes_everything(self, db_session, local_node, tenant_row):
        ex, caddy = FakeExecutor(), FakeCaddy()
        prov = TenantProvisioner(db_session, executor=ex, caddy=caddy)

        asyncio.run(prov.deprovision(tenant_row, local_node, final_backup=True))

        assert caddy.removed == ["shop1"]
        steps = [c[0] for c in ex.calls]
        assert "stop-pod" in steps
        assert "delete-quadlets" in steps
        assert "delete-subvolume" in steps
        assert "delete-user" in steps
        assert db_session.get(Tenant, "shop1") is None
        # backup final demandé avant destruction
        script_calls = [c for c in ex.calls if c[0] == "script"]
        assert any("pre-backup-dump.sh" in c[1] for c in script_calls)


class TestRenderQuadletsUsesBaseFallback:
    def test_render_uses_base_templates(self, db_session, local_node, tenant_row):
        prov = TenantProvisioner(db_session, executor=FakeExecutor(), caddy=FakeCaddy())
        rendered = prov.render_quadlets(tenant_row, "dbpw", "adminpw")
        assert "cms.network" in rendered and "cms.pod" in rendered
        assert "PublishPort=127.0.0.1:20001:80" in rendered["cms.pod"]
        assert "shop1" in rendered["cms.network"]
        # aucun secret en clair dans les quadlets
        for content in rendered.values():
            assert "dbpw" not in content and "adminpw" not in content
            json.dumps(content)  # sérialisable (sanity)
