from alembic import op
from sqlalchemy import Column, String, Uuid

revision = "createDemoSessions"
down_revision = None


def upgrade():
    op.create_table(
        "demoSessions",
        Column("sessionId", Uuid, primary_key=True),
        Column("threadId", String(36), nullable=False, unique=True),
    )


def downgrade():
    op.drop_table("demoSessions")
