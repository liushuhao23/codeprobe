"""创建运营后台独立管理员账号、会话与审计日志表。"""

from alembic import op
from sqlalchemy import Boolean, Column, DateTime, ForeignKey, String, Uuid, func, true
from sqlalchemy.dialects.postgresql import JSONB

revision = "createAdminSystem"
down_revision = "preserveReportUnlocks"


def upgrade():
    """建表并建立审计时间与目标索引。"""
    op.create_table(
        "adminAccounts",
        Column("adminId", Uuid, primary_key=True),
        Column("username", String(32), nullable=False, unique=True),
        Column("passwordHash", String(255), nullable=False),
        Column("displayName", String(64), nullable=False),
        Column("isActive", Boolean, nullable=False, server_default=true()),
        Column("createdAt", DateTime(timezone=True), nullable=False, server_default=func.now()),
        Column("updatedAt", DateTime(timezone=True), nullable=False, server_default=func.now()),
    )

    op.create_table(
        "adminSessions",
        Column("tokenDigest", String(64), primary_key=True),
        Column("adminId", Uuid, ForeignKey("adminAccounts.adminId", ondelete="CASCADE"), nullable=False),
        Column("createdAt", DateTime(timezone=True), nullable=False),
        Column("expiresAt", DateTime(timezone=True), nullable=False),
        Column("revokedAt", DateTime(timezone=True), nullable=True),
    )
    op.create_index("ixAdminSessionsAdminId", "adminSessions", ["adminId"])

    op.create_table(
        "adminAuditLogs",
        Column("auditId", Uuid, primary_key=True),
        Column("adminId", Uuid, ForeignKey("adminAccounts.adminId", ondelete="SET NULL"), nullable=True),
        Column("adminUsername", String(32), nullable=False),
        Column("action", String(48), nullable=False),
        Column("targetType", String(32), nullable=False),
        Column("targetId", String(64), nullable=False),
        Column("reason", String(240), nullable=False),
        Column("beforeValue", JSONB, nullable=True),
        Column("afterValue", JSONB, nullable=True),
        Column("requestId", String(64), nullable=False),
        Column("createdAt", DateTime(timezone=True), nullable=False, server_default=func.now()),
    )
    op.create_index("ixAdminAuditLogsCreatedAt", "adminAuditLogs", ["createdAt"])
    op.create_index("ixAdminAuditLogsTarget", "adminAuditLogs", ["targetType", "targetId"])


def downgrade():
    """逆序删除运营后台三张表。"""
    op.drop_index("ixAdminAuditLogsTarget", table_name="adminAuditLogs")
    op.drop_index("ixAdminAuditLogsCreatedAt", table_name="adminAuditLogs")
    op.drop_table("adminAuditLogs")
    op.drop_index("ixAdminSessionsAdminId", table_name="adminSessions")
    op.drop_table("adminSessions")
    op.drop_table("adminAccounts")
