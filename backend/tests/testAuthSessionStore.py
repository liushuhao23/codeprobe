"""通过真实 PostgreSQL 验证会话适配层的状态与竞争边界。"""

from datetime import datetime, timedelta, timezone
from os import environ
from secrets import token_hex
from unittest import IsolatedAsyncioTestCase, skipUnless
from uuid import uuid4

from sqlalchemy import delete, insert, select, update
from sqlalchemy.ext.asyncio import create_async_engine
from app.auth.authSessionStore import PostgresSessionStore, getTokenDigest
from app.auth.authTables import authSessions, users
from app.storage.database import getBusinessUrl


@skipUnless(environ.get("AUTH_TEST_DATABASE") == "1", "仅在隔离的 PostgreSQL 上运行会话功能测试")
class AuthSessionStoreTests(IsolatedAsyncioTestCase):
    """每例使用独立账号，并在测试后删除该账号及其会话。"""

    async def asyncSetUp(self):
        """创建真实业务引擎和测试账号。"""
        self.engine = create_async_engine(getBusinessUrl())
        self.store = PostgresSessionStore(lambda: self.engine)
        self.userId = uuid4()
        async with self.engine.begin() as connection:
            await connection.execute(insert(users).values(
                userId=self.userId, username=f"store{self.userId.hex[:16]}", passwordHash="仅测试会话存储",
            ))

    async def asyncTearDown(self):
        """清理当前用例的账号、会话和连接。"""
        async with self.engine.begin() as connection:
            await connection.execute(delete(users).where(users.c.userId == self.userId))
        await self.engine.dispose()

    async def testRevocationAndDigestOnlyStorage(self):
        """验证令牌原值不落库，撤销后重新读取无法恢复会话。"""
        sessionId = token_hex(32)
        await self.store.issue(sessionId, self.userId, None)
        self.assertIsNotNone(await self.store.findUser(sessionId))
        async with self.engine.connect() as connection:
            storedKey = await connection.scalar(
                select(authSessions.c.tokenDigest).where(authSessions.c.userId == self.userId)
            )
        self.assertEqual(storedKey, getTokenDigest(sessionId))
        self.assertNotEqual(storedKey, sessionId)

        await self.store.revoke(sessionId)
        self.assertIsNone(await self.store.findUser(sessionId))

    async def testExpirationAndRotationAreEnforcedByTheStore(self):
        """更换会话和服务器侧过期都会使旧凭证失效。"""
        previousId = token_hex(32)
        sessionId = token_hex(32)
        await self.store.issue(previousId, self.userId, None)
        await self.store.issue(sessionId, self.userId, previousId)
        self.assertIsNone(await self.store.findUser(previousId))
        self.assertIsNotNone(await self.store.findUser(sessionId))
        async with self.engine.begin() as connection:
            await connection.execute(
                update(authSessions).where(authSessions.c.tokenDigest == getTokenDigest(sessionId))
                .values(expiresAt=datetime.now(timezone.utc) - timedelta(seconds=1))
            )
        self.assertIsNone(await self.store.findUser(sessionId))
