"""在 PostgreSQL 中签发、查询和撤销服务端会话。"""

from collections.abc import Callable
from datetime import datetime, timedelta, timezone
from hashlib import sha256
from re import fullmatch
from uuid import UUID

from sqlalchemy import func, insert, select, update
from sqlalchemy.engine import RowMapping
from sqlalchemy.ext.asyncio import AsyncEngine

from app.auth.authTables import authSessions, users

sessionCookie = "codeprobeSession"
sessionLifetime = 24 * 60 * 60


def getTokenDigest(sessionId: str | None) -> str | None:
    """只接受 32 字节随机令牌的十六进制形式，返回可入库的摘要。"""
    if sessionId is None or not fullmatch(r"[0-9a-f]{64}", sessionId):
        return None
    return sha256(sessionId.encode("ascii")).hexdigest()


class PostgresSessionStore:
    """会话只能在成功登录时创建，普通请求不更新时间或凭证。"""

    def __init__(self, getEngine: Callable[[], AsyncEngine]):
        """从主应用生命周期按需取得业务库引擎。"""
        self.getEngine = getEngine

    async def issue(self, sessionId: str, userId: UUID, previousId: str | None) -> None:
        """原子创建新会话并撤销本浏览器之前的有效会话。"""
        createdAt = datetime.now(timezone.utc)
        previousDigest = getTokenDigest(previousId)
        async with self.getEngine().begin() as connection:
            if previousDigest is not None:
                await connection.execute(
                    update(authSessions)
                    .where(authSessions.c.tokenDigest == previousDigest, authSessions.c.revokedAt.is_(None))
                    .values(revokedAt=func.now())
                )
            await connection.execute(
                insert(authSessions).values(
                    tokenDigest=getTokenDigest(sessionId),
                    userId=userId,
                    createdAt=createdAt,
                    expiresAt=createdAt + timedelta(seconds=sessionLifetime),
                )
            )

    async def findUser(self, sessionId: str | None) -> RowMapping | None:
        """只读查询有效会话与账号；未知、过期或已撤销时返回空。"""
        digest = getTokenDigest(sessionId)
        if digest is None:
            return None
        async with self.getEngine().connect() as connection:
            return (await connection.execute(
                select(users.c.userId, users.c.username)
                .join(authSessions, authSessions.c.userId == users.c.userId)
                .where(
                    authSessions.c.tokenDigest == digest,
                    authSessions.c.revokedAt.is_(None),
                    authSessions.c.expiresAt > func.now(),
                    users.c.isActive.is_(True),
                )
            )).mappings().one_or_none()

    async def revoke(self, sessionId: str | None) -> None:
        """撤销当前有效会话，重复退出不产生额外记录。"""
        digest = getTokenDigest(sessionId)
        if digest is None:
            return
        async with self.getEngine().begin() as connection:
            await connection.execute(
                update(authSessions)
                .where(authSessions.c.tokenDigest == digest, authSessions.c.revokedAt.is_(None))
                .values(revokedAt=func.now())
            )
