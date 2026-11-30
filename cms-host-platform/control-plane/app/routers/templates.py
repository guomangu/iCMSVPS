"""Routeur /templates : catalogue des CMS disponibles (manifest.json)."""

import json
from pathlib import Path

from fastapi import APIRouter, Depends, HTTPException

from app.auth import require_permission
from app.config import get_settings
from app.models import ApiKey
from app.schemas import CMS_TYPES

router = APIRouter(prefix="/templates", tags=["templates"])


def _manifest(cms_type: str) -> dict:
    path = Path(get_settings().templates_dir) / cms_type / "manifest.json"
    if not path.is_file():
        raise HTTPException(status_code=404, detail=f"template inconnu : {cms_type}")
    return json.loads(path.read_text())


@router.get("")
async def list_templates(key: ApiKey = Depends(require_permission("templates:read"))) -> list[dict]:
    return [{"cms_type": cms, **_manifest(cms)} for cms in CMS_TYPES]


@router.get("/{cms_type}")
async def get_template(
    cms_type: str, key: ApiKey = Depends(require_permission("templates:read"))
) -> dict:
    if cms_type not in CMS_TYPES:
        raise HTTPException(status_code=404, detail=f"template inconnu : {cms_type}")
    return {"cms_type": cms_type, **_manifest(cms_type)}
