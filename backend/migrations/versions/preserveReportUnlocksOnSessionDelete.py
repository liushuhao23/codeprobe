"""将 reportUnlocks.sessionId 调整为可空且 ON DELETE SET NULL，防止删除项目抹除个人活动参与次数。"""

from alembic import op
from sqlalchemy import Uuid, text

revision = "preserveReportUnlocks"
down_revision = "createPointSystem"


def upgrade():
    """删除旧 CASCADE 外键、允许 sessionId 为空并重建 SET NULL 外键。"""
    op.drop_constraint("reportUnlocks_sessionId_fkey", "reportUnlocks", type_="foreignkey")
    op.alter_column("reportUnlocks", "sessionId", existing_type=Uuid, nullable=True)
    op.create_foreign_key(
        "fkReportUnlocksSessionId",
        "reportUnlocks",
        "interviewSessions",
        ["sessionId"],
        ["sessionId"],
        ondelete="SET NULL",
    )


def downgrade():
    """清理已悬空的权益行并恢复 NOT NULL + CASCADE 外键。"""
    op.execute(text('DELETE FROM "reportUnlocks" WHERE "sessionId" IS NULL'))
    op.drop_constraint("fkReportUnlocksSessionId", "reportUnlocks", type_="foreignkey")
    op.alter_column("reportUnlocks", "sessionId", existing_type=Uuid, nullable=False)
    op.create_foreign_key(
        "reportUnlocks_sessionId_fkey",
        "reportUnlocks",
        "interviewSessions",
        ["sessionId"],
        ["sessionId"],
        ondelete="CASCADE",
    )
