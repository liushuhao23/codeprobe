"""运营后台独立管理员账号、管理员会话与写操作审计日志表定义。"""

from sqlalchemy import (
    Boolean, Column, DateTime, ForeignKey, Index, String, Table, Uuid, func, true,
)
from sqlalchemy.dialects.postgresql import JSONB

from app.storage.database import metadata

adminAccounts = Table(
    "adminAccounts",
    metadata,
    Column("adminId", Uuid, primary_key=True),
    Column("username", String(32), nullable=False, unique=True),
    Column("passwordHash", String(255), nullable=False),
    Column("displayName", String(64), nullable=False),
    Column("isActive", Boolean, nullable=False, server_default=true()),
    Column("createdAt", DateTime(timezone=True), nullable=False, server_default=func.now()),
    Column("updatedAt", DateTime(timezone=True), nullable=False, server_default=func.now()),
)

adminSessions = Table(
    "adminSessions",
    metadata,
    Column("tokenDigest", String(64), primary_key=True),
    Column("adminId", Uuid, ForeignKey("adminAccounts.adminId", ondelete="CASCADE"), nullable=False),
    Column("createdAt", DateTime(timezone=True), nullable=False),
    Column("expiresAt", DateTime(timezone=True), nullable=False),
    Column("revokedAt", DateTime(timezone=True), nullable=True),
)
Index("ixAdminSessionsAdminId", adminSessions.c.adminId)

adminAuditLogs = Table(
    "adminAuditLogs",
    metadata,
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
Index("ixAdminAuditLogsCreatedAt", adminAuditLogs.c.createdAt)
Index("ixAdminAuditLogsTarget", adminAuditLogs.c.targetType, adminAuditLogs.c.targetId)
