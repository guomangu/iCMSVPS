"""Routeur /jobs : suivi des tâches longues (provisioning, backup, restore)."""

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy.orm import Session

from app.auth import enforce_tenant_ownership, require_permission
from app.database import get_db
from app.models import ApiKey, Job
from app.schemas import JobOut

router = APIRouter(prefix="/jobs", tags=["jobs"])


def _to_out(job: Job) -> JobOut:
    return JobOut(
        id=job.id,
        job_type=job.job_type,
        tenant_id=job.tenant_id,
        status=job.status,
        progress_step=job.progress_step,
        result_json=job.result_json,
        error_message=job.error_message,
        created_at=job.created_at.isoformat(),
        finished_at=job.finished_at.isoformat() if job.finished_at else None,
    )


@router.get("/{job_id}", response_model=JobOut)
async def get_job(
    job_id: str,
    db: Session = Depends(get_db),
    key: ApiKey = Depends(require_permission("jobs:read")),
) -> JobOut:
    job = db.get(Job, job_id)
    if job is None:
        raise HTTPException(status_code=404, detail="job introuvable")
    if job.tenant_id:
        enforce_tenant_ownership(key, job.tenant_id)
    return _to_out(job)
