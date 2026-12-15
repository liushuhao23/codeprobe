"""验证每日签到送积分：7 天循环、5 并发同日防重、断签重置、200 封顶风控、后台开关/配置实时生效与审计日志。"""

from asyncio import gather, run
from datetime import datetime, timedelta, timezone
from os import environ
from unittest import TestCase, skipUnless
from uuid import uuid4

from sqlalchemy import delete, insert, select, update
from sqlalchemy.ext.asyncio import create_async_engine

from app.admin.adminAuth import PublicAdmin, adminPasswordHasher
from app.admin.adminModels import AdminCheckInSettingsUpdateInput
from app.admin.adminTables import adminAccounts, adminAuditLogs
from app.auth.authTables import users
from app.points.checkInService import (
    getAdminCheckInSettings,
    getBeijingToday,
    getDailyCheckInStatus,
    performDailyCheckIn,
    updateAdminCheckInSettings,
)
from app.points.pointService import PointError, initializeUserPointsInTx
from app.points.pointTables import dailyCheckIns, pointLedger, pointSettings, userPointAccounts


@skipUnless(bool(environ.get("BUSINESS_DATABASE_URL")), "需要配置 BUSINESS_DATABASE_URL 才能运行签到真实库测试")
class RealPostgresDailyCheckInTests(TestCase):
    """在真实 PostgreSQL 上验证每日签到核心规则、并发幂等与后台实时风控。"""

    def testFullCheckInLifecycleConcurrencyCapAndAdminSwitch(self):
        async def exercise():
            engine = create_async_engine(environ["BUSINESS_DATABASE_URL"])
            adminId = uuid4()
            user1Id = uuid4()
            user2Id = uuid4()
            user3Id = uuid4()
            admin = PublicAdmin(adminId=adminId, username=f"adm_ci_{adminId.hex[:8]}", displayName="签到测试管理员")
            nowUtc = datetime.now(timezone.utc)
            today = getBeijingToday(nowUtc)

            # 记录原始全局配置，测试结束后恢复，避免污染本地环境
            originalSettings = None
            try:
                originalSettings = await getAdminCheckInSettings(engine)

                async with engine.begin() as conn:
                    await conn.execute(insert(adminAccounts).values(
                        adminId=adminId,
                        username=admin.username,
                        passwordHash=adminPasswordHasher.hash("AdminPass123!"),
                        displayName=admin.displayName,
                        isActive=True,
                    ))
                    for uid, prefix in ((user1Id, "ci1"), (user2Id, "ci2"), (user3Id, "ci3")):
                        await conn.execute(insert(users).values(
                            userId=uid,
                            username=f"{prefix}_{uid.hex[:8]}",
                            passwordHash="x",
                            isActive=True,
                        ))
                        await initializeUserPointsInTx(conn, userId=uid)
                    # 将初始签到配置归一化为默认规则（开启、1分、第7天4分、200封顶）
                    await conn.execute(
                        update(pointSettings)
                        .where(pointSettings.c.settingId == 1)
                        .values(
                            checkInEnabled=True,
                            checkInBasePoints=1,
                            checkInDay7Points=4,
                            checkInBonusCap=200,
                        )
                    )

                # 1. 新用户未签状态查询
                statusBefore = await getDailyCheckInStatus(engine, userId=user1Id, now=nowUtc)
                self.assertTrue(statusBefore.enabled)
                self.assertFalse(statusBefore.signedToday)
                self.assertEqual(statusBefore.streakDays, 0)
                self.assertEqual(statusBefore.cycleDay, 1)
                self.assertEqual(statusBefore.todayPoints, 1)
                self.assertEqual(statusBefore.weekTotalPoints, 10)
                self.assertEqual(len(statusBefore.days), 7)
                self.assertEqual(statusBefore.days[0].status, "today")
                self.assertEqual(statusBefore.days[6].points, 4)

                # 读取签到前的赠送积分余额
                async with engine.connect() as conn:
                    initialBonus = (await conn.execute(
                        select(userPointAccounts.c.bonusBalance).where(userPointAccounts.c.userId == user1Id)
                    )).scalar_one()

                # 2. 同一用户 5 并发同时签到：必须仅发放 1 次积分，只写 1 条签到记录和 1 条流水
                results = await gather(*(performDailyCheckIn(engine, userId=user1Id, now=nowUtc) for _ in range(5)))
                grantedResults = [r for r in results if not r.alreadySignedToday]
                duplicateResults = [r for r in results if r.alreadySignedToday]
                self.assertEqual(len(grantedResults), 1)
                self.assertEqual(len(duplicateResults), 4)
                self.assertEqual(grantedResults[0].pointsGranted, 1)
                self.assertFalse(grantedResults[0].capped)
                self.assertEqual(grantedResults[0].status.streakDays, 1)
                self.assertTrue(grantedResults[0].status.signedToday)

                async with engine.connect() as conn:
                    afterBonus = (await conn.execute(
                        select(userPointAccounts.c.bonusBalance).where(userPointAccounts.c.userId == user1Id)
                    )).scalar_one()
                    self.assertEqual(afterBonus, initialBonus + 1)

                    ledgerRows = (await conn.execute(
                        select(pointLedger).where(
                            pointLedger.c.userId == user1Id,
                            pointLedger.c.bizType == "dailyCheckIn",
                        )
                    )).mappings().all()
                    self.assertEqual(len(ledgerRows), 1)
                    self.assertEqual(ledgerRows[0]["bonusDelta"], 1)
                    self.assertEqual(ledgerRows[0]["purchasedDelta"], 0)

                    checkInRows = (await conn.execute(
                        select(dailyCheckIns).where(dailyCheckIns.c.userId == user1Id)
                    )).mappings().all()
                    self.assertEqual(len(checkInRows), 1)

                # 3. 第 7 天大奖 + 第 8 天跨周期（使用 user2，先预置昨日为 cycleDay=6, streakDays=6）
                async with engine.begin() as conn:
                    await conn.execute(insert(dailyCheckIns).values(
                        checkInId=uuid4(),
                        userId=user2Id,
                        checkInDate=today - timedelta(days=1),
                        streakDays=6,
                        cycleDay=6,
                        pointsGranted=1,
                        capped=False,
                    ))
                    user2InitialBonus = (await conn.execute(
                        select(userPointAccounts.c.bonusBalance).where(userPointAccounts.c.userId == user2Id)
                    )).scalar_one()

                day7Status = await getDailyCheckInStatus(engine, userId=user2Id, now=nowUtc)
                self.assertEqual(day7Status.cycleDay, 7)
                self.assertEqual(day7Status.todayPoints, 4)
                self.assertEqual(day7Status.days[6].status, "today")

                day7Result = await performDailyCheckIn(engine, userId=user2Id, now=nowUtc)
                self.assertFalse(day7Result.alreadySignedToday)
                self.assertEqual(day7Result.pointsGranted, 4)
                self.assertEqual(day7Result.status.streakDays, 7)
                self.assertEqual(day7Result.status.cycleDay, 7)
                self.assertEqual(day7Result.status.days[6].status, "done")

                async with engine.connect() as conn:
                    user2BonusAfterDay7 = (await conn.execute(
                        select(userPointAccounts.c.bonusBalance).where(userPointAccounts.c.userId == user2Id)
                    )).scalar_one()
                    self.assertEqual(user2BonusAfterDay7, user2InitialBonus + 4)

                # 验证次日（第 8 天）自动进入新周期 cycleDay=1，streakDays=7；若再隔一天断签则重置为 0
                day8Status = await getDailyCheckInStatus(engine, userId=user2Id, now=nowUtc + timedelta(days=1))
                self.assertFalse(day8Status.signedToday)
                self.assertEqual(day8Status.streakDays, 7)
                self.assertEqual(day8Status.cycleDay, 1)
                self.assertEqual(day8Status.todayPoints, 1)

                missedStatus = await getDailyCheckInStatus(engine, userId=user2Id, now=nowUtc + timedelta(days=2))
                self.assertEqual(missedStatus.streakDays, 0)
                self.assertEqual(missedStatus.cycleDay, 1)

                # 4. 赠送积分达到 200 封顶：仍允许打卡保连签，capped=True、pointsGranted=0、不写流水
                async with engine.begin() as conn:
                    await conn.execute(
                        update(userPointAccounts)
                        .where(userPointAccounts.c.userId == user3Id)
                        .values(bonusBalance=200)
                    )
                cappedStatusBefore = await getDailyCheckInStatus(engine, userId=user3Id, now=nowUtc)
                self.assertTrue(cappedStatusBefore.isBonusCapped)

                cappedResult = await performDailyCheckIn(engine, userId=user3Id, now=nowUtc)
                self.assertFalse(cappedResult.alreadySignedToday)
                self.assertTrue(cappedResult.capped)
                self.assertEqual(cappedResult.pointsGranted, 0)
                self.assertEqual(cappedResult.status.streakDays, 1)
                self.assertTrue(cappedResult.status.signedToday)

                async with engine.connect() as conn:
                    user3Bonus = (await conn.execute(
                        select(userPointAccounts.c.bonusBalance).where(userPointAccounts.c.userId == user3Id)
                    )).scalar_one()
                    self.assertEqual(user3Bonus, 200)
                    user3Ledgers = (await conn.execute(
                        select(pointLedger).where(
                            pointLedger.c.userId == user3Id,
                            pointLedger.c.bizType == "dailyCheckIn",
                        )
                    )).mappings().all()
                    self.assertEqual(len(user3Ledgers), 0)

                # 5. 后台关闭签到开关 & 修改规则：实时生效并记录审计日志
                updated = await updateAdminCheckInSettings(
                    engine,
                    admin=admin,
                    payload=AdminCheckInSettingsUpdateInput(
                        checkInEnabled=False,
                        checkInBasePoints=2,
                        checkInDay7Points=6,
                        checkInBonusCap=300,
                        reason="活动维护临时暂停签到",
                    ),
                    requestId=str(uuid4()),
                )
                self.assertFalse(updated.checkInEnabled)
                self.assertEqual(updated.checkInBasePoints, 2)
                self.assertEqual(updated.checkInDay7Points, 6)
                self.assertEqual(updated.checkInBonusCap, 300)
                self.assertEqual(updated.weekTotalPoints, 18)

                # 用户侧此时查状态应为 enabled=False，且执行签到必须抛出 409 CHECKIN_DISABLED
                pausedStatus = await getDailyCheckInStatus(engine, userId=user2Id, now=nowUtc + timedelta(days=1))
                self.assertFalse(pausedStatus.enabled)
                self.assertEqual(pausedStatus.weekTotalPoints, 18)
                with self.assertRaises(PointError) as ctx:
                    await performDailyCheckIn(engine, userId=user2Id, now=nowUtc + timedelta(days=1))
                self.assertEqual(ctx.exception.statusCode, 409)
                self.assertEqual(ctx.exception.code, "CHECKIN_DISABLED")

                async with engine.connect() as conn:
                    auditRow = (await conn.execute(
                        select(adminAuditLogs)
                        .where(
                            adminAuditLogs.c.adminId == adminId,
                            adminAuditLogs.c.action == "checkInSettingsUpdate",
                        )
                        .order_by(adminAuditLogs.c.createdAt.desc())
                    )).mappings().first()
                    self.assertIsNotNone(auditRow)
                    self.assertEqual(auditRow["reason"], "活动维护临时暂停签到")
            finally:
                async with engine.begin() as conn:
                    if originalSettings is not None:
                        await conn.execute(
                            update(pointSettings)
                            .where(pointSettings.c.settingId == 1)
                            .values(
                                checkInEnabled=originalSettings.checkInEnabled,
                                checkInBasePoints=originalSettings.checkInBasePoints,
                                checkInDay7Points=originalSettings.checkInDay7Points,
                                checkInBonusCap=originalSettings.checkInBonusCap,
                            )
                        )
                    await conn.execute(delete(dailyCheckIns).where(
                        dailyCheckIns.c.userId.in_([user1Id, user2Id, user3Id])
                    ))
                    await conn.execute(delete(pointLedger).where(
                        pointLedger.c.userId.in_([user1Id, user2Id, user3Id])
                    ))
                    await conn.execute(delete(userPointAccounts).where(
                        userPointAccounts.c.userId.in_([user1Id, user2Id, user3Id])
                    ))
                    await conn.execute(delete(users).where(
                        users.c.userId.in_([user1Id, user2Id, user3Id])
                    ))
                    await conn.execute(delete(adminAuditLogs).where(adminAuditLogs.c.adminId == adminId))
                    await conn.execute(delete(adminAccounts).where(adminAccounts.c.adminId == adminId))
                await engine.dispose()

        run(exercise())
