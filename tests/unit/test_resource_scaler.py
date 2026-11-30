"""ResourceScaler : limites valides/hors bornes, refus 409 disque, erreurs 502."""

import asyncio
import json

import pytest
from fastapi import HTTPException

from app.services.node_executor import ExecResult
from app.services.resource_scaler import ResourceScaler


class FakeExecutor:
    def __init__(self, usage: dict | None = None, fail: bool = False):
        self.calls: list[tuple] = []
        self.usage = usage or {"disk_used_gb": 2.0}
        self.fail = fail

    async def execute(self, node, *args):
        self.calls.append(args)
        if args[0] == "read-usage":
            return ExecResult(0, json.dumps(self.usage), "")
        if self.fail:
            return ExecResult(1, "", "set-property a échoué")
        return ExecResult(0, "{}", "")


class TestScale:
    def test_scale_up_ok(self, db_session, local_node, tenant_row):
        scaler = ResourceScaler(db_session, executor=FakeExecutor())
        t = asyncio.run(
            scaler.scale(
                tenant_row,
                local_node,
                cpu=200,
                memory_mb=2048,
                disk_gb=None,
                io_weight=None,
                tasks_max=None,
            )
        )
        assert t.cpu_quota_percent == 200 and t.memory_max_mb == 2048
        assert tenant_row.disk_quota_gb == 10  # inchangé

    def test_disk_reduction_below_usage_409(self, db_session, local_node, tenant_row):
        scaler = ResourceScaler(db_session, executor=FakeExecutor(usage={"disk_used_gb": 8.5}))
        with pytest.raises(HTTPException) as exc:
            asyncio.run(
                scaler.scale(
                    tenant_row,
                    local_node,
                    cpu=None,
                    memory_mb=None,
                    disk_gb=5,
                    io_weight=None,
                    tasks_max=None,
                )
            )
        assert exc.value.status_code == 409
        assert "8.5" in exc.value.detail

    def test_disk_reduction_above_usage_ok(self, db_session, local_node, tenant_row):
        scaler = ResourceScaler(db_session, executor=FakeExecutor(usage={"disk_used_gb": 2.0}))
        t = asyncio.run(
            scaler.scale(
                tenant_row,
                local_node,
                cpu=None,
                memory_mb=None,
                disk_gb=8,
                io_weight=None,
                tasks_max=None,
            )
        )
        assert t.disk_quota_gb == 8

    def test_executor_failure_502(self, db_session, local_node, tenant_row):
        scaler = ResourceScaler(db_session, executor=FakeExecutor(fail=True))
        with pytest.raises(HTTPException) as exc:
            asyncio.run(
                scaler.scale(
                    tenant_row,
                    local_node,
                    cpu=300,
                    memory_mb=None,
                    disk_gb=None,
                    io_weight=None,
                    tasks_max=None,
                )
            )
        assert exc.value.status_code == 502

    def test_metrics_shape(self, db_session, local_node, tenant_row):
        scaler = ResourceScaler(db_session, executor=FakeExecutor())
        m = asyncio.run(scaler.metrics(tenant_row, local_node))
        assert m["tenant"] == "shop1"
        assert m["limits"]["cpu_quota_percent"] == 100
        assert m["usage"]["disk_used_gb"] == 2.0
