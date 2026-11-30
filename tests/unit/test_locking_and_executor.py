"""Verrous par tenant (anti race condition) et exécution sans shell."""

import asyncio

import pytest

from app.locking import TenantLockManager
from app.services.node_executor import NodeExecutor, sanitize_arg


class TestTenantLocks:
    def test_same_tenant_serialized(self):
        mgr = TenantLockManager()
        order = []

        async def worker(name: str, delay: float) -> None:
            async with mgr.tenant_lock("shop1"):
                order.append(f"{name}-in")
                await asyncio.sleep(delay)
                order.append(f"{name}-out")

        async def run():
            await asyncio.gather(worker("a", 0.05), worker("b", 0.0))

        asyncio.run(run())
        assert order == ["a-in", "a-out", "b-in", "b-out"] or order == [
            "b-in",
            "b-out",
            "a-in",
            "a-out",
        ]

    def test_different_tenants_concurrent(self):
        mgr = TenantLockManager()
        state = {"active": 0, "max": 0}

        async def worker(tenant: str) -> None:
            async with mgr.tenant_lock(tenant):
                state["active"] += 1
                state["max"] = max(state["max"], state["active"])
                await asyncio.sleep(0.02)
                state["active"] -= 1

        async def run():
            await asyncio.gather(*(worker(f"t{i}") for i in range(5)))

        asyncio.run(run())
        assert state["max"] == 5


class TestNodeExecutor:
    def test_sanitize_rejects_control_chars(self):
        with pytest.raises(ValueError):
            sanitize_arg("a\x00b")
        with pytest.raises(ValueError):
            sanitize_arg("a\nb")
        assert sanitize_arg("tenant_10001") == "tenant_10001"

    def test_local_helper_uses_argv_list(self, monkeypatch):
        captured = {}

        async def fake_run(argv):
            captured["argv"] = argv

            class R:
                returncode = 0
                stdout = b""
                stderr = b""

                @property
                def ok(self):
                    return True

            return R()

        ex = NodeExecutor(helper="/usr/local/libexec/cms-platform/cms-tenant-admin.sh")
        monkeypatch.setattr(ex, "_run", fake_run)
        asyncio.run(ex.run_local_helper("read-usage", "10001", "/srv/tenants"))
        assert captured["argv"][:3] == [
            "sudo",
            "-n",
            "/usr/local/libexec/cms-platform/cms-tenant-admin.sh",
        ]
        assert captured["argv"][3:] == ["read-usage", "10001", "/srv/tenants"]

    def test_no_shell_true_anywhere(self):
        import inspect

        from app.services import node_executor

        src = inspect.getsource(node_executor)
        assert "shell=True" not in src
