"""新增不可变证据诊断报告表 diagnosisReports，支持降级报告与历史回溯。"""

from alembic import op
from sqlalchemy import Column, DateTime, ForeignKey, Integer, String, Uuid, func, text
from sqlalchemy.dialects.postgresql import JSONB

revision = "createDiagnosisReports"
down_revision = "addUsageRecordDimensions"


def upgrade():
    """创建诊断报告快照表及按用户、按项目查询索引。"""
    op.create_table(
        "diagnosisReports",
        Column("reportId", Uuid, primary_key=True),
        Column(
            "sessionId", Uuid,
            ForeignKey("interviewSessions.sessionId", ondelete="CASCADE"),
            nullable=False, unique=True,
        ),
        Column("userId", Uuid, ForeignKey("users.userId", ondelete="CASCADE"), nullable=False),
        Column("projectId", Uuid, ForeignKey("projects.projectId", ondelete="CASCADE"), nullable=False),
        Column("resumeId", Uuid, ForeignKey("resumes.resumeId", ondelete="SET NULL"), nullable=True),
        Column("projectRevision", Integer, nullable=False),
        Column("rubricVersion", String(32), nullable=False, server_default=text("'frontend-v1'")),
        Column("seniorityBand", String(24), nullable=False, server_default=text("'mid_2_5'")),
        Column("reportMode", String(24), nullable=False, server_default=text("'full'")),
        Column("coverageStatus", String(24), nullable=False, server_default=text("'adequate'")),
        Column("projectSnapshot", JSONB, nullable=False),
        Column("summary", JSONB, nullable=False),
        Column("findings", JSONB, nullable=False),
        Column("createdAt", DateTime(timezone=True), nullable=False, server_default=func.now()),
        Column("updatedAt", DateTime(timezone=True), nullable=False, server_default=func.now()),
    )
    op.create_index("ixDiagnosisReportsUserCreatedAt", "diagnosisReports", ["userId", "createdAt"])
    op.create_index("ixDiagnosisReportsProject", "diagnosisReports", ["projectId"])


def downgrade():
    """回退时删除诊断报告表及相关索引。"""
    op.drop_index("ixDiagnosisReportsProject", table_name="diagnosisReports")
    op.drop_index("ixDiagnosisReportsUserCreatedAt", table_name="diagnosisReports")
    op.drop_table("diagnosisReports")
