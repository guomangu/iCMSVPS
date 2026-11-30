"""Routeur /nodes : nœuds Fedora de la plateforme (local auto-enregistré)."""

from fastapi import APIRouter, Depends
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.auth import require_permission
from app.database import get_db
from app.models import ApiKey, Node
from app.schemas import NodeCreate

router = APIRouter(prefix="/nodes", tags=["nodes"])


@router.get("")
async def list_nodes(
    db: Session = Depends(get_db),
    key: ApiKey = Depends(require_permission("nodes:read")),
) -> list[dict]:
    nodes = db.execute(select(Node)).scalars().all()
    return [
        {
            "id": n.id,
            "hostname": n.hostname,
            "public_ip": n.public_ip,
            "is_local": n.is_local,
            "ssh_user": n.ssh_user,
            "ssh_port": n.ssh_port,
        }
        for n in nodes
    ]


@router.post("", status_code=201)
async def register_node(
    body: NodeCreate,
    db: Session = Depends(get_db),
    key: ApiKey = Depends(require_permission("nodes:create")),
) -> dict:
    node = Node(
        hostname=body.hostname,
        public_ip=body.public_ip,
        ssh_user=body.ssh_user,
        ssh_port=body.ssh_port,
        is_local=False,
    )
    db.add(node)
    db.commit()
    return {"id": node.id, "hostname": node.hostname, "public_ip": node.public_ip}
