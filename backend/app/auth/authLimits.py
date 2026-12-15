"""使用 PostgreSQL 原子扣减认证请求的固定窗口额度。"""

from datetime import datetime, timedelta, timezone
from hashlib import sha256
from math import ceil

from sqlalchemy import case, or_, select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncEngine

from app.auth.authTables import authLimits

windowSeconds = 15 * 60


async def consumeAuthBudget(
    engine: AsyncEngine, buckets: list[tuple[str, int]], *, durationSeconds: int = windowSeconds,
) -> int | None:
    """按来源、账号的固定顺序尝试扣额度；受限时返回等待秒数。"""
    now = datetime.now(timezone.utc)
    expiresAt = now + timedelta(seconds=durationSeconds)
    async with engine.begin() as connection:
        for key, limit in buckets:
            bucketKey = sha256(key.encode()).hexdigest()
            expired = authLimits.c.expiresAt <= now
            statement = insert(authLimits).values(bucketKey=bucketKey, attemptCount=1, expiresAt=expiresAt)
            result = await connection.scalar(statement.on_conflict_do_update(
                index_elements=[authLimits.c.bucketKey],
                set_={
                    "attemptCount": case((expired, 1), else_=authLimits.c.attemptCount + 1),
                    "expiresAt": case((expired, expiresAt), else_=authLimits.c.expiresAt),
                },
                where=or_(expired, authLimits.c.attemptCount < limit),
            ).returning(authLimits.c.attemptCount))
            if result is None:
                resetAt = await connection.scalar(
                    select(authLimits.c.expiresAt).where(authLimits.c.bucketKey == bucketKey)
                )
                return max(1, ceil((resetAt - now).total_seconds()))
    return None
