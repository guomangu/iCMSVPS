"""Ajoute payload_json et locked_at à jobs (worker asynchrone sans broker).

Revision ID: 0002_job_payload_locked_at
Revises: 0001_initial
Create Date: 2025-01-02 00:00:00
"""

import sqlalchemy as sa

from alembic import op

revision = "0002_job_payload_locked_at"
down_revision = "0001_initial"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("jobs", sa.Column("payload_json", sa.Text(), nullable=True))
    op.add_column("jobs", sa.Column("locked_at", sa.DateTime(timezone=True), nullable=True))


def downgrade() -> None:
    op.drop_column("jobs", "locked_at")
    op.drop_column("jobs", "payload_json")
