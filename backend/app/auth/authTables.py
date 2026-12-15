"""业务库中的用户、登录会话和认证限流记录。"""

from sqlalchemy import Boolean, Column, DateTime, ForeignKey, Integer, String, Table, Uuid, func, true

from app.storage.database import metadata

users = Table(
    "users",
    metadata,
    Column("userId", Uuid, primary_key=True),
    Column("username", String(32), nullable=False, unique=True),
    Column("passwordHash", String(255), nullable=False),
    Column("isActive", Boolean, nullable=False, server_default=true()),
    Column("createdAt", DateTime(timezone=True), nullable=False, server_default=func.now()),
)

authSessions = Table(
    "authSessions",
    metadata,
    Column("tokenDigest", String(64), primary_key=True),
    Column("userId", Uuid, ForeignKey("users.userId", ondelete="CASCADE"), nullable=False),
    Column("createdAt", DateTime(timezone=True), nullable=False),
    Column("expiresAt", DateTime(timezone=True), nullable=False),
    Column("revokedAt", DateTime(timezone=True)),
)

authLimits = Table(
    "authLimits",
    metadata,
    Column("bucketKey", String(64), primary_key=True),
    Column("attemptCount", Integer, nullable=False),
    Column("expiresAt", DateTime(timezone=True), nullable=False, index=True),
)
