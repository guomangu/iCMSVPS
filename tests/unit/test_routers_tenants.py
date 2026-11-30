"""Routers /tenants : codes HTTP, auth réelle (Bearer en DB), validation, 403 ai_agent."""

import pytest
from fastapi.testclient import TestClient

from app.auth import generate_api_key
from app.database import get_db
from app.main import app
from app.models import ApiKey


def _make_key(db_session, scope: str, allowed: str | None = None) -> tuple[ApiKey, str]:
    raw, prefix, hashed = generate_api_key()
    key = ApiKey(
        name=f"test-{scope}",
        key_prefix=prefix,
        key_hash=hashed,
        scope=scope,
        allowed_tenant_id=allowed,
        is_active=True,
    )
    db_session.add(key)
    db_session.commit()
    return key, raw


@pytest.fixture()
def client(db_session, monkeypatch):
    def override_db():
        yield db_session

    app.dependency_overrides[get_db] = override_db
    _key, raw = _make_key(db_session, "admin")

    class FakeProvisioner:
        def __init__(self, db, **kwargs):
            pass

        async def provision(self, spec, node, job=None):
            from app.models import Tenant

            t = Tenant(
                slug=spec.slug,
                node_id=node.id,
                uid=10001,
                cms_type=spec.cms_type,
                status="active",
                default_subdomain=f"{spec.slug}.example.com",
                published_port=20000,
                cpu_quota_percent=spec.cpu_quota_percent,
                memory_max_mb=spec.memory_max_mb,
                disk_quota_gb=spec.disk_quota_gb,
            )
            db_session.add(t)
            db_session.commit()
            if job:
                job.status = "done"
                job.tenant_id = spec.slug
                db_session.commit()
            return t

        async def deprovision(self, tenant, node, final_backup=True):
            db_session.delete(tenant)
            db_session.commit()

    monkeypatch.setattr("app.routers.tenants.TenantProvisioner", FakeProvisioner)
    with TestClient(app) as c:
        yield c, raw
    app.dependency_overrides.clear()


def _auth(raw: str) -> dict:
    return {"Authorization": f"Bearer {raw}"}


class TestAuth:
    def test_no_token_401(self, client):
        c, _ = client
        assert c.get("/api/v1/tenants").status_code == 401

    def test_bad_token_401(self, client):
        c, _ = client
        assert c.get("/api/v1/tenants", headers=_auth("wrong")).status_code == 401

    def test_admin_token_200(self, client):
        c, raw = client
        assert c.get("/api/v1/tenants", headers=_auth(raw)).status_code == 200


class TestValidation:
    def test_invalid_slug_422(self, client):
        c, raw = client
        r = c.post(
            "/api/v1/tenants",
            headers=_auth(raw),
            json={
                "slug": "Bad Slug;rm",
                "cms_type": "wordpress",
                "cpu_quota_percent": 100,
                "memory_max_mb": 1024,
                "disk_quota_gb": 10,
            },
        )
        assert r.status_code == 422

    def test_reserved_slug_422(self, client):
        c, raw = client
        r = c.post(
            "/api/v1/tenants",
            headers=_auth(raw),
            json={
                "slug": "api",
                "cms_type": "wordpress",
                "cpu_quota_percent": 100,
                "memory_max_mb": 1024,
                "disk_quota_gb": 10,
            },
        )
        assert r.status_code == 422

    def test_bounds_422(self, client):
        c, raw = client
        r = c.post(
            "/api/v1/tenants",
            headers=_auth(raw),
            json={
                "slug": "shop9",
                "cms_type": "wordpress",
                "cpu_quota_percent": 100000,
                "memory_max_mb": 1024,
                "disk_quota_gb": 10,
            },
        )
        assert r.status_code == 422

    def test_create_then_conflict_409(self, client, local_node):
        c, raw = client
        payload = {
            "slug": "shop9",
            "cms_type": "wordpress",
            "cpu_quota_percent": 100,
            "memory_max_mb": 1024,
            "disk_quota_gb": 10,
        }
        assert c.post("/api/v1/tenants", headers=_auth(raw), json=payload).status_code == 201
        assert c.post("/api/v1/tenants", headers=_auth(raw), json=payload).status_code == 409

    def test_get_tenant_404(self, client):
        c, raw = client
        assert c.get("/api/v1/tenants/nope", headers=_auth(raw)).status_code == 404

    def test_get_tenant_200_with_capabilities(self, client, tenant_row):
        c, raw = client
        r = c.get("/api/v1/tenants/shop1", headers=_auth(raw))
        assert r.status_code == 200
        assert r.json()["capabilities"] == ["change_password"]

    def test_change_password_501_for_ghost(self, client, db_session, local_node):
        from app.models import Tenant

        c, raw = client
        db_session.add(
            Tenant(
                slug="ghost1",
                node_id=local_node.id,
                uid=10002,
                cms_type="ghost",
                status="active",
                default_subdomain="ghost1.example.com",
                published_port=20002,
                cpu_quota_percent=100,
                memory_max_mb=1024,
                disk_quota_gb=10,
            )
        )
        db_session.commit()
        r = c.post(
            "/api/v1/tenants/ghost1/admin-password",
            headers=_auth(raw),
            json={"new_password": "S3cure!Passw0rd-long"},
        )
        assert r.status_code == 501


class TestScopes:
    def test_ai_agent_cannot_delete(self, client, db_session, tenant_row):
        c, _ = client
        _, ai_raw = _make_key(db_session, "ai_agent")
        r = c.delete("/api/v1/tenants/shop1", headers=_auth(ai_raw))
        assert r.status_code == 403

    def test_client_scope_other_tenant_403(self, client, db_session, tenant_row):
        c, _ = client
        _, cli_raw = _make_key(db_session, "client", allowed="other")
        r = c.get("/api/v1/tenants/shop1", headers=_auth(cli_raw))
        assert r.status_code == 403

    def test_client_scope_own_tenant_200(self, client, db_session, tenant_row):
        c, _ = client
        _, cli_raw = _make_key(db_session, "client", allowed="shop1")
        r = c.get("/api/v1/tenants/shop1", headers=_auth(cli_raw))
        assert r.status_code == 200
