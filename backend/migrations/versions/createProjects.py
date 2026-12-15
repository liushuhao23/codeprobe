"""增建项目经历表，保留已有账号和会话。"""

from alembic import op
from sqlalchemy import Column, DateTime, ForeignKey, Integer, String, Uuid, func, text

revision = "createProjects"
down_revision = "createAuthTables"


def upgrade():
    """创建项目表、用户外键和最近更新时间查询索引。"""
    op.create_table(
        "projects",
        Column("projectId", Uuid, primary_key=True),
        Column("userId", Uuid, ForeignKey("users.userId", ondelete="CASCADE"), nullable=False),
        Column("projectName", String(120), nullable=False),
        Column("projectDescription", String(3000), nullable=False),
        Column("techStack", String(1000)),
        Column("workContent", String(3000), nullable=False),
        Column("workResults", String(3000), nullable=False),
        Column("revision", Integer, nullable=False, server_default=text("1")),
        Column("createdAt", DateTime(timezone=True), nullable=False, server_default=func.now()),
        Column("updatedAt", DateTime(timezone=True), nullable=False, server_default=func.now()),
    )
    op.create_index("ixProjectsUserUpdatedAt", "projects", ["userId", "updatedAt"])


def downgrade():
    """回退时仅移除项目表及其索引。"""
    op.drop_table("projects")
