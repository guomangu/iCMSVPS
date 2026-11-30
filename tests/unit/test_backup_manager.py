"""BackupManager : déclenchement, gestion d'erreurs, liste des snapshots."""

import asyncio

import pytest

from app.models import BackupRecord
from app.services.backup_manager import BackupManager
from app.services.node_executor import ExecResult


class FakeExecutor:
    def __init__(self, fail_at: str | None = None):
        self.calls: list[tuple] = []
        self.fail_at = fail_at

    async def run_script(self, node, script, *args):
        self.calls.append((script, *args))
        if self.fail_at and self.fail_at in script:
            return ExecResult(1, "", "restic indisponible")
        if "restic-snapshot" in script:
            return ExecResult(0, "abc123\n", "")
        return ExecResult(0, "", "")


class TestBackup:
    def test_trigger_backup_success(self, db_session, local_node, tenant_row):
        mgr = BackupManager(db_session, executor=FakeExecutor())
        record = asyncio.run(mgr.trigger_backup(tenant_row, local_node, "api:admin"))
        assert record.status == "done"
        assert record.snapshot_id == "abc123"
        scripts = [c[0] for c in mgr.executor.calls]
        assert any("pre-backup-dump.sh" in s for s in scripts)
        assert any("restic-snapshot.sh" in s for s in scripts)

    def test_trigger_backup_failure_marks_error(self, db_session, local_node, tenant_row):
        mgr = BackupManager(db_session, executor=FakeExecutor(fail_at="pre-backup-dump"))
        with pytest.raises(RuntimeError, match="pre-backup-dump"):
            asyncio.run(mgr.trigger_backup(tenant_row, local_node, "api:admin"))
        record = db_session.query(BackupRecord).filter_by(tenant_id="shop1").one()
        assert record.status == "error"

    def test_list_backups_ordered(self, db_session, tenant_row):
        for snap in ["s1", "s2", "s3"]:
            db_session.add(BackupRecord(tenant_id="shop1", snapshot_id=snap, status="done"))
        db_session.commit()
        mgr = BackupManager(db_session, executor=FakeExecutor())
        backups = mgr.list_backups(tenant_row)
        assert [b.snapshot_id for b in backups] == ["s3", "s2", "s1"]
