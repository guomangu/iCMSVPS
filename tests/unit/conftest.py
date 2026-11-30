import os
import sys
import tempfile
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "control-plane"))
sys.path.insert(0, str(ROOT / "mcp-server"))

# Base SQLite temporaire pour toute la session de tests (avant tout import app.*).
_TMP_DB = os.path.join(tempfile.mkdtemp(prefix="cms-test-"), "test.db")
os.environ.setdefault("DATABASE_URL", f"sqlite:///{_TMP_DB}")
os.environ.setdefault("TEMPLATES_DIR", str(ROOT / "templates" / "cms"))

from sqlalchemy import create_engine  # noqa: E402
from sqlalchemy.orm import sessionmaker  # noqa: E402
from sqlalchemy.pool import StaticPool  # noqa: E402

from app import models  # noqa: E402,F401  (peuple Base.metadata)
from app.database import Base, engine  # noqa: E402

Base.metadata.create_all(engine)


@pytest.fixture()
def db_session():
    # StaticPool : une seule connexion partagée entre threads (TestClient tourne
    # dans un thread worker, sinon chaque thread aurait sa base :memory: vide).
    engine2 = create_engine(
        "sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool
    )
    Base.metadata.create_all(engine2)
    session = sessionmaker(bind=engine2)()
    try:
        yield session
    finally:
        session.close()


@pytest.fixture()
def local_node(db_session):
    from app.models import Node

    node = Node(hostname="local", public_ip="203.0.113.10", is_local=True)
    db_session.add(node)
    db_session.commit()
    return node


@pytest.fixture()
def tenant_row(db_session, local_node):
    from app.models import Tenant

    t = Tenant(
        slug="shop1",
        node_id=local_node.id,
        uid=10001,
        cms_type="wordpress",
        status="active",
        default_subdomain="shop1.example.com",
        published_port=20001,
        cpu_quota_percent=100,
        memory_max_mb=1024,
        disk_quota_gb=10,
    )
    db_session.add(t)
    db_session.commit()
    return t
