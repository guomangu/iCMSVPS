"""Worker asynchrone ultra-léger (SANS broker : Redis/Celery interdits).

Boucle de scrutation sobre de la table `jobs` (SQLite WAL partagée avec
l'API) :
- réclame atomiquement le prochain job `pending` (UPDATE ... WHERE status
  encore 'pending', vérifié par rowcount) ;
- exécute le handler correspondant avec mise à jour d'état
  (running -> succeeded/failed) et journalisation structurée ;
- reprend les jobs orphelins (`running` dont locked_at est trop vieux) ;
- arrêt gracieux sur SIGTERM/SIGINT (termine le job en cours avant de quitter).

Lancement : python -m app.worker   (unité systemd cms-worker.service).
"""

import asyncio
import contextlib
import json
import logging
import os
import signal
import sys
from collections.abc import Awaitable, Callable
from datetime import UTC, datetime, timedelta
from typing import Any

from sqlalchemy import select, update

from app.database import SessionLocal
from app.models import Job, Node, Tenant, utcnow

log = logging.getLogger("cms-worker")

POLL_INTERVAL = float(os.environ.get("WORKER_POLL_INTERVAL", "2"))
STALE_AFTER = int(os.environ.get("WORKER_STALE_AFTER_SECONDS", "600"))

Handler = Callable[[Any, Job], Awaitable[None]]


def recover_stale_jobs(db, stale_after: int = STALE_AFTER) -> int:
    """Jobs `running` dont le verrou est périmé -> repassés en `pending`."""
    cutoff = datetime.now(UTC) - timedelta(seconds=stale_after)
    result = db.execute(
        update(Job)
        .where(Job.status == "running", Job.locked_at.isnot(None), Job.locked_at < cutoff)
        .values(status="pending", locked_at=None, progress_step="requeued-after-timeout")
    )
    db.commit()
    return result.rowcount or 0


def claim_next_job(db) -> Job | None:
    """Réclamation atomique du plus ancien job pending (rowcount vérifié)."""
    job = (
        db.execute(select(Job).where(Job.status == "pending").order_by(Job.created_at).limit(1))
        .scalars()
        .first()
    )
    if job is None:
        return None
    result = db.execute(
        update(Job)
        .where(Job.id == job.id, Job.status == "pending")
        .values(status="running", locked_at=utcnow(), progress_step="claimed")
    )
    db.commit()
    if (result.rowcount or 0) == 0:
        return None  # perdu la course avec un autre worker
    db.refresh(job)
    return job


def _finish(db, job: Job, ok: bool, error: str | None = None, result: dict | None = None) -> None:
    job.status = "succeeded" if ok else "failed"
    job.error_message = error
    if result is not None:
        job.result_json = json.dumps(result)
    job.finished_at = utcnow()
    job.locked_at = None
    db.commit()


async def _handle_provision(db, job: Job) -> None:
    from app.schemas import TenantCreate
    from app.services.tenant_provisioner import TenantProvisioner

    payload = json.loads(job.payload_json or "{}")
    spec = TenantCreate(**payload["spec"])
    node = db.get(Node, payload["node_id"])
    if node is None:
        raise RuntimeError(f"nœud {payload.get('node_id')} introuvable")
    await TenantProvisioner(db).provision(spec, node, job)


async def _handle_backup(db, job: Job) -> None:
    from app.services.backup_manager import BackupManager

    tenant = db.get(Tenant, job.tenant_id)
    if tenant is None:
        raise RuntimeError(f"tenant {job.tenant_id} introuvable")
    node = db.get(Node, tenant.node_id)
    await BackupManager(db).trigger_backup(tenant, node, job=job)


async def _handle_delete(db, job: Job) -> None:
    from app.services.tenant_provisioner import TenantProvisioner

    tenant = db.get(Tenant, job.tenant_id)
    if tenant is None:
        return
    payload = json.loads(job.payload_json or "{}")
    node = db.get(Node, tenant.node_id)
    await TenantProvisioner(db).deprovision(
        tenant, node, final_backup=payload.get("final_backup", True)
    )


async def _handle_restore(db, job: Job) -> None:
    from app.services.node_executor import NodeExecutor

    tenant = db.get(Tenant, job.tenant_id)
    if tenant is None:
        raise RuntimeError(f"tenant {job.tenant_id} introuvable")
    payload = json.loads(job.payload_json or "{}")
    node = db.get(Node, tenant.node_id)
    executor = NodeExecutor()
    r = await executor.run_script(
        node,
        "scripts/backup/restore-tenant.sh",
        "--tenant",
        f"tenant_{tenant.uid}",
        "--snapshot",
        payload.get("snapshot", "latest"),
    )
    if not r.ok:
        raise RuntimeError(r.stderr.strip())


HANDLERS: dict[str, Handler] = {
    "provision": _handle_provision,
    "backup": _handle_backup,
    "delete": _handle_delete,
    "restore": _handle_restore,
}


async def run_once(db) -> bool:
    """Exécute au plus un job. Retourne True si un job a été traité."""
    job = claim_next_job(db)
    if job is None:
        return False
    log.info("job %s (%s) démarré", job.id, job.job_type)
    handler = HANDLERS.get(job.job_type)
    if handler is None:
        _finish(db, job, ok=False, error=f"job_type inconnu: {job.job_type}")
        return True
    try:
        await handler(db, job)
        db.refresh(job)
        if job.status not in ("succeeded", "failed"):
            _finish(db, job, ok=True, result={"status": job.status})
        log.info("job %s terminé: %s", job.id, job.status)
    except Exception as exc:  # noqa: BLE001
        log.exception("job %s en échec", job.id)
        db.refresh(job)
        _finish(db, job, ok=False, error=str(exc))
    return True


async def amain(stop_event: asyncio.Event) -> None:
    while not stop_event.is_set():
        db = SessionLocal()
        try:
            n = recover_stale_jobs(db)
            if n:
                log.warning("%d job(s) orphelin(s) remis en pending", n)
            await run_once(db)
        except Exception:  # noqa: BLE001
            log.exception("erreur de boucle worker")
        finally:
            db.close()
        with contextlib.suppress(TimeoutError):
            await asyncio.wait_for(stop_event.wait(), timeout=POLL_INTERVAL)


def main() -> None:
    logging.basicConfig(
        level=os.environ.get("LOG_LEVEL", "INFO"),
        format="%(asctime)s %(levelname)s %(name)s %(message)s",
        stream=sys.stdout,
    )
    stop_event = asyncio.Event()
    loop = asyncio.new_event_loop()

    def _stop(*_args) -> None:
        log.info("signal reçu, arrêt gracieux (job en cours terminé avant sortie)")
        stop_event.set()

    for sig in (signal.SIGTERM, signal.SIGINT):
        loop.add_signal_handler(sig, _stop)
    try:
        loop.run_until_complete(amain(stop_event))
    finally:
        loop.close()
    log.info("worker arrêté proprement")


if __name__ == "__main__":
    main()
