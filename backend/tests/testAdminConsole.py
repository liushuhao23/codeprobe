"""验证独立运营后台的身份隔离、用户启停、人工调分防负余额与幂等、配置/活动乐观锁、审计日志与北京时间用量汇总。"""

from asyncio import run
from datetime import datetime, timedelta, timezone
from os import environ
from secrets import token_hex
from unittest import TestCase, skipUnless
from uuid import uuid4

from fastapi.testclient import TestClient
from pydantic import ValidationError
from sqlalchemy import delete, insert, select, update
from sqlalchemy.ext.asyncio import create_async_engine

from app.admin.adminAuth import AdminError, PublicAdmin, adminPasswordHasher
from app.admin.adminModels import (
    AdminCampaignCreateInput, AdminCampaignUpdateInput, AdminPointAdjustInput,
    AdminPointSettingsUpdateInput, AdminUserStatusUpdateInput,
)
from app.admin.adminService import (
    adjustUserPoints, createAdminCampaign, listAdminAuditLogs, listAdminPointAccounts,
    listAdminUsers, summarizeAdminUsage, updateAdminCampaign, updateAdminPointSettings,
    updateAdminUserStatus,
)
from app.admin.adminTables import adminAccounts, adminAuditLogs
from app.auth.authSessionStore import sessionCookie
from app.auth.authTables import authSessions, users
from app.interview.interviewTables import usageRecords
from app.points.pointService import initializeUserPointsInTx
from app.points.pointTables import pointCampaigns
from app.site.siteModels import AdminSiteSettingsUpdateInput
from app.site.siteService import (
    getAdminSiteSettings, getPublicSiteSettings, updateAdminSiteSettings,
)
from app.site.siteTables import siteSettings
from main import app


class AdminIsolationHttpTests(TestCase):
    """验证普通用户凭证与未登录请求完全无权访问运营后台接口。"""

    def testRegularUserCookieCannotAccessAdminEndpoints(self):
        """未登录或仅携带普通用户 Cookie 访问 /api/v1/admin/* 必须返回 401，无来源写请求返回 403。"""
        client = TestClient(app)
        self.addCleanup(client.close)
        userHeaders = {"Cookie": f"{sessionCookie}={token_hex(32)}"}
        self.assertEqual(client.get("/api/v1/admin/me", headers=userHeaders).status_code, 401)
        self.assertEqual(client.get("/api/v1/admin/users", headers=userHeaders).status_code, 401)
        self.assertEqual(client.get("/api/v1/admin/points/accounts", headers=userHeaders).status_code, 401)
        self.assertEqual(client.get("/api/v1/admin/site/settings", headers=userHeaders).status_code, 401)
        self.assertEqual(
            client.patch(
                "/api/v1/admin/site/settings",
                headers=userHeaders,
                json={"expectedVersion": 1, "siteName": "越权改名", "reason": "非法测试"},
            ).status_code,
            403,
        )
        self.assertEqual(
            client.post("/api/v1/admin/auth/login", json={"username": "admin", "password": "password123"}).status_code,
            403,
        )

    def testSiteSettingsInputValidation(self):
        """站点项目名称必须为 1～32 字符单行文本，拒绝纯空白、换行与超长输入。"""
        valid = AdminSiteSettingsUpdateInput(expectedVersion=1, siteName="  新项问  ", reason="品牌升级")
        self.assertEqual(valid.siteName, "新项问")
        for invalidName in ("", "   ", "项问\n换行", "a" * 33):
            with self.assertRaises(ValidationError):
                AdminSiteSettingsUpdateInput(expectedVersion=1, siteName=invalidName, reason="非法名称测试")


@skipUnless(bool(environ.get("BUSINESS_DATABASE_URL")), "需要配置 BUSINESS_DATABASE_URL 才能运行后台真实库测试")
class RealPostgresAdminServiceTests(TestCase):
    """在真实 PostgreSQL 上验证后台用户管理、积分调分、活动乐观锁、审计落库与北京时间用量看板。"""

    def testUserDisablePointAdjustCampaignOptimisticLockAndAudit(self):
        async def exercise():
            engine = create_async_engine(environ["BUSINESS_DATABASE_URL"])
            adminId = uuid4()
            userId = uuid4()
            campaignId = None
            admin = PublicAdmin(adminId=adminId, username=f"adm_{adminId.hex[:8]}", displayName="测试管理员")
            now = datetime.now(timezone.utc)
            try:
                async with engine.begin() as conn:
                    await conn.execute(insert(adminAccounts).values(
                        adminId=adminId,
                        username=admin.username,
                        passwordHash=adminPasswordHasher.hash("AdminPass123!"),
                        displayName=admin.displayName,
                        isActive=True,
                    ))
                    await conn.execute(insert(users).values(
                        userId=userId,
                        username=f"usr_{userId.hex[:8]}",
                        passwordHash="x",
                        isActive=True,
                    ))
                    await initializeUserPointsInTx(conn, userId=userId)
                    await conn.execute(insert(authSessions).values(
                        tokenDigest=token_hex(32),
                        userId=userId,
                        createdAt=now,
                        expiresAt=now + timedelta(hours=1),
                    ))

                # 1. 用户管理：分页查出用户并停用，验证同事务撤销用户会话并写入审计日志
                userList = await listAdminUsers(engine, keyword=f"usr_{userId.hex[:8]}")
                self.assertEqual(userList.total, 1)
                detail = await updateAdminUserStatus(
                    engine,
                    admin=admin,
                    userId=userId,
                    payload=AdminUserStatusUpdateInput(isActive=False, reason="风控测试停用"),
                    requestId=str(uuid4()),
                )
                self.assertFalse(detail.isActive)
                async with engine.connect() as conn:
                    activeSessions = await conn.scalar(
                        select(authSessions.c.tokenDigest).where(
                            authSessions.c.userId == userId,
                            authSessions.c.revokedAt.is_(None),
                        )
                    )
                self.assertIsNone(activeSessions)

                # 2. 积分管理：购买积分调分无单号被拒 422；扣超余额被拒 409；赠送 +50 成功且同幂等键重放不重复加分
                with self.assertRaises(AdminError) as orderErr:
                    await adjustUserPoints(
                        engine,
                        admin=admin,
                        userId=userId,
                        payload=AdminPointAdjustInput(
                            bucket="purchased", delta=10, reason="补发购买积分", idempotencyKey=f"adj-o-{uuid4().hex[:8]}",
                        ),
                        requestId=str(uuid4()),
                    )
                self.assertEqual(orderErr.exception.code, "ORDER_ID_REQUIRED")

                with self.assertRaises(AdminError) as negErr:
                    await adjustUserPoints(
                        engine,
                        admin=admin,
                        userId=userId,
                        payload=AdminPointAdjustInput(
                            bucket="bonus", delta=-500, reason="超额扣减测试", idempotencyKey=f"adj-n-{uuid4().hex[:8]}",
                        ),
                        requestId=str(uuid4()),
                    )
                self.assertEqual(negErr.exception.code, "INSUFFICIENT_BALANCE")

                idemKey = f"adj-ok-{uuid4().hex[:8]}"
                adj1 = await adjustUserPoints(
                    engine,
                    admin=admin,
                    userId=userId,
                    payload=AdminPointAdjustInput(
                        bucket="bonus", delta=50, reason="活动补偿加分", idempotencyKey=idemKey,
                    ),
                    requestId=str(uuid4()),
                )
                self.assertEqual(adj1.bonusBalance, 150)
                self.assertFalse(adj1.idempotentReplay)

                adjReplay = await adjustUserPoints(
                    engine,
                    admin=admin,
                    userId=userId,
                    payload=AdminPointAdjustInput(
                        bucket="bonus", delta=50, reason="活动补偿加分", idempotencyKey=idemKey,
                    ),
                    requestId=str(uuid4()),
                )
                self.assertTrue(adjReplay.idempotentReplay)
                self.assertEqual(adjReplay.bonusBalance, 150)

                accList = await listAdminPointAccounts(engine, keyword=f"usr_{userId.hex[:8]}")
                self.assertEqual(accList.items[0].totalBalance, 150)

                # 3. 优惠活动新建 + 乐观锁冲突检测
                created = await createAdminCampaign(
                    engine,
                    admin=admin,
                    payload=AdminCampaignCreateInput(
                        name="运营测试5折",
                        description="测试活动",
                        discountType="percent",
                        discountValue=50,
                        startsAt=now - timedelta(minutes=1),
                        endsAt=now + timedelta(hours=2),
                        isEnabled=True,
                        maxUsesPerUser=2,
                        maxTotalUses=20,
                    ),
                    requestId=str(uuid4()),
                )
                campaignId = created.campaignId
                updated = await updateAdminCampaign(
                    engine,
                    admin=admin,
                    campaignId=campaignId,
                    payload=AdminCampaignUpdateInput(expectedVersion=1, isEnabled=False, reason="临时下线"),
                    requestId=str(uuid4()),
                )
                self.assertFalse(updated.isEnabled)
                self.assertEqual(updated.version, 2)

                with self.assertRaises(AdminError) as verErr:
                    await updateAdminCampaign(
                        engine,
                        admin=admin,
                        campaignId=campaignId,
                        payload=AdminCampaignUpdateInput(expectedVersion=1, isEnabled=True, reason="旧版本覆盖"),
                        requestId=str(uuid4()),
                    )
                self.assertEqual(verErr.exception.code, "CAMPAIGN_VERSION_CONFLICT")

                with self.assertRaises(AdminError) as settingErr:
                    await updateAdminPointSettings(
                        engine,
                        admin=admin,
                        payload=AdminPointSettingsUpdateInput(
                            expectedVersion=9999, registerBonusPoints=100, reportBasePoints=10, reason="旧版本测试",
                        ),
                        requestId=str(uuid4()),
                    )
                self.assertEqual(settingErr.exception.code, "SETTINGS_VERSION_CONFLICT")

                # 4. 北京时间 Token 看板（含未知用量）与审计日志查询
                async with engine.begin() as conn:
                    await conn.execute(insert(usageRecords).values([
                        {
                            "recordId": uuid4(), "userId": userId, "nodeName": "generateQuestion",
                            "attemptNumber": 1, "modelName": "test-adm-model",
                            "promptTokens": 120, "completionTokens": 80, "totalTokens": 200, "status": "succeeded",
                        },
                        {
                            "recordId": uuid4(), "userId": userId, "nodeName": "projectParse",
                            "attemptNumber": 1, "modelName": "test-adm-model",
                            "promptTokens": None, "completionTokens": None, "totalTokens": None, "status": "readTimeout",
                        },
                    ]))
                usage = await summarizeAdminUsage(engine)
                self.assertGreaterEqual(usage.totalCalls, 2)
                self.assertGreaterEqual(usage.unknownCalls, 1)

                logs = await listAdminAuditLogs(engine, page=1, pageSize=20)
                actions = {item.action for item in logs.items}
                self.assertIn("userStatusUpdate", actions)
                self.assertIn("pointAdminAdjust", actions)
                self.assertIn("campaignCreate", actions)
                self.assertIn("campaignUpdate", actions)

                # 5. 站点配置：修改项目名称后公开读接口同步生效、旧版本号冲突拦截并写入审计日志
                originalSite = await getAdminSiteSettings(engine)
                try:
                    updatedSite = await updateAdminSiteSettings(
                        engine,
                        admin=admin,
                        payload=AdminSiteSettingsUpdateInput(
                            expectedVersion=originalSite.version,
                            siteName="测试新名称",
                            reason="测试站点改名",
                        ),
                        requestId=str(uuid4()),
                    )
                    self.assertEqual(updatedSite.siteName, "测试新名称")
                    self.assertEqual(updatedSite.version, originalSite.version + 1)
                    publicSite = await getPublicSiteSettings(engine)
                    self.assertEqual(publicSite.siteName, "测试新名称")
                    with self.assertRaises(AdminError) as siteVerErr:
                        await updateAdminSiteSettings(
                            engine,
                            admin=admin,
                            payload=AdminSiteSettingsUpdateInput(
                                expectedVersion=originalSite.version,
                                siteName="旧版本覆盖",
                                reason="乐观锁测试",
                            ),
                            requestId=str(uuid4()),
                        )
                    self.assertEqual(siteVerErr.exception.code, "SITE_SETTINGS_VERSION_CONFLICT")
                    siteLogs = await listAdminAuditLogs(engine, action="siteSettingsUpdate", page=1, pageSize=5)
                    self.assertGreaterEqual(siteLogs.total, 1)
                finally:
                    async with engine.begin() as conn:
                        await conn.execute(
                            update(siteSettings)
                            .where(siteSettings.c.settingId == 1)
                            .values(siteName=originalSite.siteName, version=originalSite.version)
                        )
            finally:
                async with engine.begin() as conn:
                    if campaignId is not None:
                        await conn.execute(delete(pointCampaigns).where(pointCampaigns.c.campaignId == campaignId))
                    await conn.execute(delete(adminAuditLogs).where(adminAuditLogs.c.adminId == adminId))
                    await conn.execute(delete(adminAccounts).where(adminAccounts.c.adminId == adminId))
                    await conn.execute(delete(users).where(users.c.userId == userId))
                await engine.dispose()

        run(exercise())
