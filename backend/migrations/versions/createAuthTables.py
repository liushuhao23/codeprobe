"""建立认证所需的业务表，保留已有的 M0 会话。"""

from alembic import op
from sqlalchemy import Boolean, Column, DateTime, ForeignKey, Integer, String, Uuid, func, true

revision = "createAuthTables"
down_revision = "createDemoSessions"


def upgrade():
    """按外键依赖顺序创建认证表。"""
    op.create_table(
        "users",
        Column("userId", Uuid, primary_key=True),
        Column("username", String(32), nullable=False, unique=True),
        Column("passwordHash", String(255), nullable=False),
        Column("isActive", Boolean, nullable=False, server_default=true()),
        Column("createdAt", DateTime(timezone=True), nullable=False, server_default=func.now()),
    )
    op.create_table(
        "authSessions",
        Column("tokenDigest", String(64), primary_key=True),
        Column("userId", Uuid, ForeignKey("users.userId", ondelete="CASCADE"), nullable=False),
        Column("createdAt", DateTime(timezone=True), nullable=False),
        Column("expiresAt", DateTime(timezone=True), nullable=False),
        Column("revokedAt", DateTime(timezone=True)),
    )
    op.create_table(
        "authLimits",
        Column("bucketKey", String(64), primary_key=True),
        Column("attemptCount", Integer, nullable=False),
        Column("expiresAt", DateTime(timezone=True), nullable=False),
    )
    op.create_index("ix_authLimits_expiresAt", "authLimits", ["expiresAt"])


def downgrade():
    """移除认证表，不改动 M0 会话表。"""
    op.drop_table("authLimits")
    op.drop_table("authSessions")
    op.drop_table("users")
