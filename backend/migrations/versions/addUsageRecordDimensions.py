"""为模型用量账本补充简历、项目归属维度与总令牌数字段。"""

from alembic import op
from sqlalchemy import Column, ForeignKey, Integer, Uuid

revision = "addUsageRecordDimensions"
down_revision = "createInterviewTables"


def upgrade():
    """增加 resumeId、projectId、totalTokens 与按天/按项目聚合索引，删除业务实体时保留账单。"""
    op.add_column(
        "usageRecords",
        Column("resumeId", Uuid, ForeignKey("resumes.resumeId", ondelete="SET NULL"), nullable=True),
    )
    op.add_column(
        "usageRecords",
        Column("projectId", Uuid, ForeignKey("projects.projectId", ondelete="SET NULL"), nullable=True),
    )
    op.add_column("usageRecords", Column("totalTokens", Integer, nullable=True))
    op.create_index("ixUsageRecordsCreatedAt", "usageRecords", ["createdAt"])
    op.create_index("ixUsageRecordsProject", "usageRecords", ["projectId"])


def downgrade():
    """回退时移除新增维度列与索引。"""
    op.drop_index("ixUsageRecordsProject", table_name="usageRecords")
    op.drop_index("ixUsageRecordsCreatedAt", table_name="usageRecords")
    op.drop_column("usageRecords", "totalTokens")
    op.drop_column("usageRecords", "projectId")
    op.drop_column("usageRecords", "resumeId")
