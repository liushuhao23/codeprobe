"""增建简历版本表，并为项目表补充可选所属简历标识。"""

from alembic import op
from sqlalchemy import Column, DateTime, ForeignKey, String, Uuid, func, text

revision = "createResumes"
down_revision = "createProjects"


def upgrade():
    """创建简历版本表，并给项目表添加可空 resumeId 外键与查询索引。"""
    op.create_table(
        "resumes",
        Column("resumeId", Uuid, primary_key=True),
        Column("userId", Uuid, ForeignKey("users.userId", ondelete="CASCADE"), nullable=False),
        Column("resumeName", String(120), nullable=False),
        Column("sourceType", String(20), nullable=False, server_default=text("'resumeImport'")),
        Column("createdAt", DateTime(timezone=True), nullable=False, server_default=func.now()),
        Column("updatedAt", DateTime(timezone=True), nullable=False, server_default=func.now()),
    )
    op.create_index("ixResumesUserCreatedAt", "resumes", ["userId", "createdAt"])
    op.add_column(
        "projects",
        Column("resumeId", Uuid, ForeignKey("resumes.resumeId", ondelete="SET NULL"), nullable=True),
    )
    op.create_index("ixProjectsUserResumeId", "projects", ["userId", "resumeId"])


def downgrade():
    """回退时移除项目表简历外键列并删除简历版本表。"""
    op.drop_index("ixProjectsUserResumeId", table_name="projects")
    op.drop_column("projects", "resumeId")
    op.drop_table("resumes")
