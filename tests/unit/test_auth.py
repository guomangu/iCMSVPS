"""Auth : hash constant-time, matrice de scopes, ownership client, plafonds IA."""

import pytest
from fastapi import HTTPException

from app.auth import (
    PERMISSIONS,
    enforce_ai_ceilings,
    enforce_tenant_ownership,
    generate_api_key,
    hash_key,
)
from app.models import ApiKey


def _key(scope: str, allowed: str | None = None, active: bool = True) -> ApiKey:
    raw, prefix, hashed = generate_api_key()
    k = ApiKey(
        name="t",
        key_prefix=prefix,
        key_hash=hashed,
        scope=scope,
        allowed_tenant_id=allowed,
        is_active=active,
    )
    k.raw = raw  # attribut de test uniquement
    return k


class TestHashing:
    def test_hash_stable_and_hex(self):
        raw, _, hashed = generate_api_key()
        assert hashed == hash_key(raw)
        assert len(hashed) == 64

    def test_distinct_keys_distinct_hashes(self):
        assert generate_api_key()[2] != generate_api_key()[2]


class TestPermissionMatrix:
    def test_ai_agent_cannot_delete(self):
        assert "tenants:delete" not in PERMISSIONS["ai_agent"]

    def test_client_scope_is_self_only(self):
        for perm in PERMISSIONS["client"]:
            assert perm.endswith(":self")

    def test_admin_has_delete(self):
        assert "tenants:delete" in PERMISSIONS["admin"]

    def test_billing_has_delete_but_no_logs(self):
        assert "tenants:delete" in PERMISSIONS["billing"]
        assert "tenants:logs" not in PERMISSIONS["billing"]


class TestOwnership:
    def test_client_own_tenant_ok(self):
        enforce_tenant_ownership(_key("client", allowed="shop1"), "shop1")

    def test_client_other_tenant_403(self):
        with pytest.raises(HTTPException) as exc:
            enforce_tenant_ownership(_key("client", allowed="shop1"), "shop2")
        assert exc.value.status_code == 403

    def test_non_client_scope_passes(self):
        enforce_tenant_ownership(_key("admin"), "whatever")


class TestAiCeilings:
    def test_within_limits_ok(self):
        enforce_ai_ceilings(_key("ai_agent"), cpu=100, memory_mb=1024, disk_gb=10)

    def test_over_cpu_rejected(self):
        with pytest.raises(HTTPException) as exc:
            enforce_ai_ceilings(_key("ai_agent"), cpu=99999, memory_mb=1024, disk_gb=10)
        assert exc.value.status_code == 403

    def test_non_ai_scope_ignored(self):
        enforce_ai_ceilings(_key("admin"), cpu=99999, memory_mb=999999, disk_gb=99999)


class TestPermissionDependency:
    def test_ai_agent_delete_forbidden(self):
        import asyncio

        from app.auth import require_permission

        checker = require_permission("tenants:delete")
        with pytest.raises(HTTPException) as exc:
            asyncio.run(checker(_key("ai_agent")))
        assert exc.value.status_code == 403

    def test_admin_delete_allowed(self):
        import asyncio

        from app.auth import require_permission

        checker = require_permission("tenants:delete")
        assert asyncio.run(checker(_key("admin"))).scope == "admin"

    def test_client_read_other_tenant_permission_ok_but_ownership_blocks(self):
        import asyncio

        from app.auth import require_permission

        checker = require_permission("tenants:read")
        key = _key("client", allowed="shop1")
        assert asyncio.run(checker(key)).scope == "client"
        with pytest.raises(HTTPException):
            enforce_tenant_ownership(key, "shop2")


class TestRedaction:
    def test_redact_sensitive_keys(self):
        from app.models import redact_sensitive

        data = {
            "user": "bob",
            "password": "s3cret",
            "api_token": "tok",
            "nested": {"secret": "x", "ok": 1},
            "list": [{"token": "y"}, "plain"],
        }
        out = redact_sensitive(data)
        assert out["password"] == "***"
        assert out["api_token"] == "***"
        assert out["nested"]["secret"] == "***"
        assert out["nested"]["ok"] == 1
        assert out["list"][0]["token"] == "***"
        assert out["list"][1] == "plain"
        assert out["user"] == "bob"
