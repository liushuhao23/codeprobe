"""增建项目技术声明表，按项目修订号隔离可考察声明与原文证据。"""

from alembic import op
from sqlalchemy import Column, DateTime, ForeignKey, Integer, String, Uuid, func, text
from sqlalchemy.dialects.postgresql import JSONB

revision = "createProjectClaims"
down_revision = "createResumes"


def upgrade():
    """创建技术声明表及项目修订查询索引。"""
    op.create_table(
        "projectClaims",
        Column("claimId", Uuid, primary_key=True),
        Column("projectId", Uuid, ForeignKey("projects.projectId", ondelete="CASCADE"), nullable=False),
        Column("userId", Uuid, ForeignKey("users.userId", ondelete="CASCADE"), nullable=False),
        Column("projectRevision", Integer, nullable=False),
        Column("claimText", String(300), nullable=False),
        Column("sourceType", String(20), nullable=False),
        Column("sourceField", String(32), nullable=True),
        Column("evidenceQuote", String(1000), nullable=True),
        Column("knowledgePoints", JSONB, nullable=False, server_default=text("'[]'::jsonb")),
        Column("status", String(20), nullable=False, server_default=text("'pending'")),
        Column("sortOrder", Integer, nullable=False, server_default=text("0")),
        Column("createdAt", DateTime(timezone=True), nullable=False, server_default=func.now()),
        Column("updatedAt", DateTime(timezone=True), nullable=False, server_default=func.now()),
    )
    op.create_index("ixProjectClaimsProjectRevision", "projectClaims", ["projectId", "projectRevision"])
    op.create_index("ixProjectClaimsUserProject", "projectClaims", ["userId", "projectId"])


def downgrade():
    """回退时移除项目技术声明表及其索引。"""
    op.drop_table("projectClaims")
