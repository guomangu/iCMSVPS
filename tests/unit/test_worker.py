"""Worker : claim atomique, reprise des jobs orphelins, dispatch, états."""

import asyncio
import json
from datetime import timedelta

from app import worker
from app.models import Job, utcnow


def _job(job_id: str, status: str = "pending", job_type: str = "backup", **kw) -> Job:
    j = Job(id=job_id, job_type=job_type, status=status, progress_step="", **kw)
    return j


class TestClaim:
    def test_claim_oldest_pending(self, db_session):
        db_session.add(_job("b", created_at=utcnow()))
        db_session.add(_job("a", created_at=utcnow() - timedelta(minutes=1)))
        db_session.commit()
        job = worker.claim_next_job(db_session)
        assert job is not None and job.id == "a"
        assert job.status == "running" and job.locked_at is not None

    def test_claim_empty(self, db_session):
        assert worker.claim_next_job(db_session) is None

    def test_claim_skips_non_pending(self, db_session):
        db_session.add(_job("x", status="running"))
        db_session.add(_job("y", status="succeeded"))
        db_session.commit()
        assert worker.claim_next_job(db_session) is None


class TestRecoverStale:
    def test_stale_running_requeued(self, db_session):
        old = utcnow() - timedelta(seconds=3600)
        db_session.add(_job("old", status="running", locked_at=old))
        db_session.add(_job("recent", status="running", locked_at=utcnow()))
        db_session.add(_job("pend", status="pending"))
        db_session.commit()
        n = worker.recover_stale_jobs(db_session, stale_after=600)
        assert n == 1
        db_session.expire_all()
        assert db_session.get(Job, "old").status == "pending"
        assert db_session.get(Job, "old").locked_at is None
        assert db_session.get(Job, "recent").status == "running"


class TestRunOnce:
    def test_dispatch_backup_handler(self, db_session, tenant_row, local_node, monkeypatch):
        called = {}

        async def fake_backup(db, job):
            called["yes"] = True
            worker._finish(db, job, ok=True, result={"snapshot": "s1"})

        monkeypatch.setitem(worker.HANDLERS, "backup", fake_backup)
        db_session.add(_job("j1", job_type="backup", tenant_id="shop1"))
        db_session.commit()
        assert asyncio.run(worker.run_once(db_session)) is True
        assert called.get("yes")
        db_session.expire_all()
        assert db_session.get(Job, "j1").status == "succeeded"

    def test_unknown_job_type_fails(self, db_session):
        db_session.add(_job("j2", job_type="inconnu"))
        db_session.commit()
        assert asyncio.run(worker.run_once(db_session)) is True
        db_session.expire_all()
        job = db_session.get(Job, "j2")
        assert job.status == "failed" and "inconnu" in job.error_message

    def test_handler_exception_marks_failed(self, db_session, monkeypatch):
        async def boom(db, job):
            raise RuntimeError("provision cassé")

        monkeypatch.setitem(worker.HANDLERS, "backup", boom)
        db_session.add(_job("j3", job_type="backup", tenant_id="shop1"))
        db_session.commit()
        asyncio.run(worker.run_once(db_session))
        db_session.expire_all()
        job = db_session.get(Job, "j3")
        assert job.status == "failed" and "provision cassé" in job.error_message

    def test_payload_roundtrip(self, db_session):
        payload = {"spec": {"slug": "s", "cms_type": "wordpress"}, "node_id": 1}
        db_session.add(_job("j4", job_type="provision", payload_json=json.dumps(payload)))
        db_session.commit()
        job = worker.claim_next_job(db_session)
        assert json.loads(job.payload_json)["node_id"] == 1
