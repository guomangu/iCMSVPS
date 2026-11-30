"""Gestion des sauvegardes : dump SQL à chaud + snapshot Restic (via Backrest
sur 127.0.0.1:9898), suivi par Job, et BackupRecord en base."""

import json
import secrets
from datetime import UTC, datetime

from sqlalchemy.orm import Session

from app.config import get_settings
from app.models import BackupRecord, Job, Tenant
from app.services.node_executor import NodeExecutor


class BackupManager:
    def __init__(self, db: Session, executor: NodeExecutor | None = None) -> None:
        self.db = db
        self.executor = executor or NodeExecutor()
        self.settings = get_settings()

    def _job(self, job_type: str, tenant: Tenant, triggered_by: str) -> Job:
        job = Job(
            id=secrets.token_hex(16),
            job_type=job_type,
            tenant_id=tenant.slug,
            status="running",
            progress_step="dump",
        )
        self.db.add(job)
        self.db.commit()
        return job

    async def trigger_backup(
        self, tenant: Tenant, node, triggered_by: str = "api", job: Job | None = None
    ) -> BackupRecord:
        job = job or self._job("backup", tenant, triggered_by)
        record = BackupRecord(
            tenant_id=tenant.slug,
            snapshot_id="pending",
            status="running",
            triggered_by=triggered_by,
        )
        self.db.add(record)
        self.db.commit()
        try:
            job.progress_step = "dump"
            self.db.commit()
            r = await self.executor.run_script(
                node,
                f"{self.settings.templates_dir}/../scripts/backup/pre-backup-dump.sh",
                "--tenant",
                f"tenant_{tenant.uid}",
            )
            if not r.ok:
                raise RuntimeError(f"pre-backup-dump: {r.stderr.strip()}")
            job.progress_step = "snapshot"
            self.db.commit()
            r = await self.executor.run_script(
                node,
                f"{self.settings.templates_dir}/../scripts/backup/restic-snapshot.sh",
                "--tenant",
                f"tenant_{tenant.uid}",
            )
            if not r.ok:
                raise RuntimeError(f"restic snapshot: {r.stderr.strip()}")
            snapshot_id = r.stdout.strip().splitlines()[-1] if r.stdout.strip() else "unknown"
            record.snapshot_id = snapshot_id
            record.status = "done"
            job.status = "done"
            job.result_json = json.dumps({"snapshot_id": snapshot_id, "tenant": tenant.slug})
        except Exception as exc:  # noqa: BLE001
            record.status = "error"
            job.status = "error"
            job.error_message = str(exc)
            raise
        finally:
            job.finished_at = datetime.now(UTC)
            self.db.commit()
        return record

    def list_backups(self, tenant: Tenant) -> list[BackupRecord]:
        return (
            self.db.query(BackupRecord)
            .filter(BackupRecord.tenant_id == tenant.slug)
            .order_by(BackupRecord.created_at.desc(), BackupRecord.id.desc())
            .all()
        )
