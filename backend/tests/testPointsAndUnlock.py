"""M3.1 积分规则、优惠报价签名、HTTP 权限与真实 PostgreSQL 并发防双扣/名额争用/原路退款测试。"""

from asyncio import gather, run
from datetime import datetime, timedelta, timezone
from os import environ
from secrets import token_hex
from unittest import TestCase, skipUnless
from unittest.mock import AsyncMock, patch
from uuid import uuid4

from fastapi.testclient import TestClient
from sqlalchemy import delete, func, insert, select, update
from sqlalchemy.ext.asyncio import create_async_engine

from app.auth.authRoutes import appOrigin, sessionCookie
from app.auth.authTables import users
from app.interview.interviewTables import interviewSessions, interviewTurns
from app.interview.reportWorker import getSessionReportStatus
from app.points.pointService import (
    PointError, buildUnlockQuote, calculateDiscountedPoints, initializeUserPointsInTx,
    refundFailedReportDelivery, signQuotePayload, unlockSessionReportInTx, verifyQuoteToken,
)
from app.points.pointTables import pointCampaigns, pointLedger, reportUnlocks, userPointAccounts
from app.projects.projectTables import projects
from main import app


class PointCalculationAndSecurityTests(TestCase):
    """离线单元测试：验证三类优惠计算、报价签名防篡改及积分接口权限。"""

    def testDiscountCalculationFollowsSpec(self):
        """折扣向上取整、直减最低 0、一口价不高于原价。"""
        self.assertEqual(calculateDiscountedPoints(10, "percent", 50), 5)
        self.assertEqual(calculateDiscountedPoints(10, "percent", 33), 4)  # 3.3 向上取整为 4
        self.assertEqual(calculateDiscountedPoints(10, "percent", 0), 0)
        self.assertEqual(calculateDiscountedPoints(10, "fixedOff", 2), 8)
        self.assertEqual(calculateDiscountedPoints(10, "fixedOff", 50), 0)
        self.assertEqual(calculateDiscountedPoints(10, "fixedPrice", 0), 0)
        self.assertEqual(calculateDiscountedPoints(10, "fixedPrice", 25), 10)

    def testQuoteTokenDetectsTamperingAndExpiration(self):
        """篡改签名或过期的报价令牌必须被拒绝。"""
        futureExp = int((datetime.now(timezone.utc) + timedelta(minutes=5)).timestamp())
        token = signQuotePayload({"u": "u1", "s": "s1", "pp": 5, "exp": futureExp})
        self.assertIsNotNone(verifyQuoteToken(token))
        self.assertIsNone(verifyQuoteToken(token[:-1] + ("0" if token[-1] != "0" else "1")))

        expired = signQuotePayload({"u": "u1", "s": "s1", "pp": 5, "exp": 1000})
        self.assertIsNone(verifyQuoteToken(expired))

    def testPointEndpointsRequireAuthentication(self):
        """未登录访问 /api/v1/points/me 与 /api/v1/points/ledger 返回 401。"""
        client = TestClient(app)
        self.addCleanup(client.close)
        self.assertEqual(client.get("/api/v1/points/me").status_code, 401)
        self.assertEqual(client.get("/api/v1/points/ledger").status_code, 401)

    def testDiagnosisGraphRespectsMaxModelCallsBudgetAndKeepsFailedUsage(self):
        """P1 回归：单场 maxModelCalls=1 时不因自动重试突破上限，且图节点失败时保留全部 Token 明细。"""
        async def exercise():
            from langgraph.checkpoint.memory import MemorySaver
            from app.interview.diagnosisGraph import buildDiagnosisGraph
            from app.interview.modelGateway import RawModelReply

            calls = 0

            async def failingInvoker(_instruction, _payload, _draftType):
                nonlocal calls
                calls += 1
                return RawModelReply(content="{bad-json", modelName="test-model", promptTokens=100, completionTokens=30)

            graph = buildDiagnosisGraph(MemorySaver(), rawInvoker=failingInvoker)
            config = {"configurable": {"thread_id": f"budget-{uuid4()}"}}
            await graph.ainvoke({
                "sessionId": str(uuid4()),
                "seniorityBand": "mid_2_5",
                "projectSummary": {"projectName": "预算测试", "techStack": "Vue 3"},
                "claims": [],
                "limits": {"maxQuestions": 8, "maxFollowupsPerTopic": 3, "maxModelCalls": 1},
            }, config)
            snap = await graph.aget_state(config)
            self.assertEqual(calls, 1)
            self.assertEqual(snap.values["modelCallsUsed"], 1)
            self.assertEqual(len(snap.values["lastUsageEvents"]), 1)
            self.assertEqual(snap.values["lastUsageEvents"][0]["promptTokens"], 100)
            self.assertEqual(snap.values["lastUsageEvents"][0]["completionTokens"], 30)
            self.assertEqual(snap.values["lastUsageEvents"][0]["status"], "schemaValidation")

        run(exercise())

    def testPersistCollectedUsageRetriesAndLogsWarningOnFailure(self):
        """P1 回归：解析阶段 Token 写账失败时重试 1 次、记录脱敏告警并入待补记队列，库恢复后自动补齐。"""
        async def exercise():
            from contextlib import asynccontextmanager
            from app.projects.projectParser import (
                flushPendingUsageBacklog, pendingUsageBacklog, persistCollectedUsage,
            )

            pendingUsageBacklog.clear()
            attempts = 0
            flushedRows = 0

            class FailingEngine:
                @asynccontextmanager
                async def begin(self):
                    nonlocal attempts
                    attempts += 1
                    raise RuntimeError("db down")
                    yield

            class WorkingConn:
                async def execute(self, _stmt, rows=None):
                    nonlocal flushedRows
                    flushedRows += len(rows or [])

            class WorkingEngine:
                @asynccontextmanager
                async def begin(self):
                    yield WorkingConn()

            with self.assertLogs("uvicorn.error.projectUsage", level="WARNING") as captured:
                ok = await persistCollectedUsage(
                    FailingEngine(),
                    userId=uuid4(),
                    events=[{
                        "nodeName": "projectParse",
                        "attemptNumber": 1,
                        "modelName": "test-model",
                        "promptTokens": 88,
                        "completionTokens": 22,
                        "status": "succeeded",
                    }],
                    retryDelaySeconds=0.0,
                )
            self.assertFalse(ok)
            self.assertEqual(attempts, 2)
            self.assertEqual(len(pendingUsageBacklog), 1)
            self.assertTrue(any("projectParse:test-model:88/22:succeeded" in line for line in captured.output))

            # 插入一条永久失败（IntegrityError）的队头坏记录，验证它不会堵住后面的正常记录，且保留原 occurredAt
            from sqlalchemy.exc import IntegrityError
            badUserId = uuid4()
            pendingUsageBacklog.appendleft({
                "userId": badUserId,
                "projectId": None,
                "resumeId": None,
                "events": [{"nodeName": "projectParse", "modelName": "m", "promptTokens": 1, "completionTokens": 1, "status": "succeeded"}],
                "occurredAt": datetime.now(timezone.utc) - timedelta(hours=2),
                "attempts": 0,
            })

            capturedCreatedAt = []

            class SelectiveConn:
                async def execute(self, _stmt, rows=None):
                    nonlocal flushedRows
                    for r in (rows or []):
                        if r["userId"] == badUserId:
                            raise IntegrityError("stmt", {}, Exception("fk"))
                        capturedCreatedAt.append(r.get("createdAt"))
                        flushedRows += 1

            class SelectiveEngine:
                @asynccontextmanager
                async def begin(self):
                    yield SelectiveConn()

            with self.assertLogs("uvicorn.error.projectUsage", level="WARNING"):
                replayed = await flushPendingUsageBacklog(SelectiveEngine())
            self.assertEqual(replayed, 1)
            self.assertEqual(flushedRows, 1)
            self.assertEqual(len(pendingUsageBacklog), 0)
            self.assertIsNotNone(capturedCreatedAt[0])

        run(exercise())

    def testShieldedStreamStepCompletesEvenWhenClientDisconnects(self):
        """P1 回归：流式连接断开触发 CancelledError 时，已启动的后端步骤仍能完整收敛落库与释放租约。"""
        async def exercise():
            from asyncio import CancelledError, Event, create_task, sleep
            from app.interview.sessionRoutes import runShieldedStreamStep

            started = Event()
            finished = Event()

            async def innerWork():
                started.set()
                await sleep(0.05)
                finished.set()
                return "done"

            outer = create_task(runShieldedStreamStep(innerWork()))
            await started.wait()
            outer.cancel()
            with self.assertRaises(CancelledError):
                await outer
            await sleep(0.08)
            self.assertTrue(finished.is_set())

        run(exercise())


@skipUnless(bool(environ.get("BUSINESS_DATABASE_URL")), "需要配置 BUSINESS_DATABASE_URL 才能运行真实 PostgreSQL 并发测试")
class RealPostgresPointsConcurrencyTests(TestCase):
    """使用真实 PostgreSQL 验证并发解锁防双扣、两类积分混合扣减与原路退款、最后 1 个活动名额争用。"""

    def testConcurrentUnlockNoDoubleChargeAndExactRefund(self):
        """5 路并发用不同幂等键同时解锁同一会话：仅扣 1 次、先扣购买再扣赠送，失败原路全额退回。"""
        async def exercise():
            engine = create_async_engine(environ["BUSINESS_DATABASE_URL"])
            userId = uuid4()
            projectId = uuid4()
            sessionId = uuid4()
            try:
                async with engine.begin() as conn:
                    await conn.execute(insert(users).values(
                        userId=userId,
                        username=f"pt_conc_{userId.hex[:10]}",
                        passwordHash="not-used-in-test",
                    ))
                    # 验证注册同事务赠分幂等性（连续调两次只发 1 次）
                    await initializeUserPointsInTx(conn, userId=userId)
                    await initializeUserPointsInTx(conn, userId=userId)
                    # 设为混合余额：赠送 10 + 购买 4 = 14（原价 10 应先扣 4 购买 + 再扣 6 赠送）
                    await conn.execute(
                        update(userPointAccounts)
                        .where(userPointAccounts.c.userId == userId)
                        .values(bonusBalance=10, purchasedBalance=4)
                    )
                    await conn.execute(insert(projects).values(
                        projectId=projectId, userId=userId, projectName="并发测试项目",
                        projectDescription="desc", techStack="Vue 3", workContent="work", workResults="res",
                    ))
                    await conn.execute(insert(interviewSessions).values(
                        sessionId=sessionId, userId=userId, projectId=projectId, projectRevision=1,
                        threadId=f"diag-{sessionId}", snapshot={"projectName": "并发测试项目"},
                        plan={"topics": [{"topicId": "t1", "criterionName": "组件", "claimText": "封装"}]},
                        status="completed", currentTurnNumber=1, stopReason="natural",
                    ))
                    await conn.execute(insert(interviewTurns).values(
                        turnId=uuid4(), sessionId=sessionId, turnNumber=1, questionId=uuid4(),
                        topicId="t1", criterionId="frontend.component", questionIntent="main",
                        questionText="测试问题", answerStatus="answered", answerText="测试真实回答内容",
                    ))

                # 先校验 GET 只读接口返回 locked 且不暴露 report 正文
                statusBefore = await getSessionReportStatus(engine, userId=userId, sessionId=sessionId)
                self.assertEqual(statusBefore.status, "locked")
                self.assertIsNone(statusBefore.report)
                self.assertIsNotNone(statusBefore.quote)
                quoteToken = statusBefore.quote.quoteToken
                expectedPaid = statusBefore.quote.paidPoints

                # 5 路并发同时用不同幂等键点击解锁同一会话
                results = await gather(*(
                    unlockSessionReportInTx(
                        engine,
                        userId=userId,
                        sessionId=sessionId,
                        quoteToken=quoteToken,
                        idempotencyKey=f"conc-unlock-{idx}-{uuid4().hex[:8]}",
                    )
                    for idx in range(5)
                ))

                # 验证只有 1 路真正派发任务，且数据库严格只扣了 1 次积分
                dispatchedCount = sum(1 for _, shouldDispatch in results if shouldDispatch)
                self.assertEqual(dispatchedCount, 1)

                async with engine.connect() as conn:
                    acc = (await conn.execute(
                        select(userPointAccounts).where(userPointAccounts.c.userId == userId)
                    )).mappings().one()
                    unlockCount = await conn.scalar(
                        select(func.count()).select_from(reportUnlocks).where(reportUnlocks.c.sessionId == sessionId)
                    )
                    chargeLedgerCount = await conn.scalar(
                        select(func.count()).select_from(pointLedger).where(
                            pointLedger.c.userId == userId,
                            pointLedger.c.bizType == "reportUnlock",
                        )
                    )
                self.assertEqual(unlockCount, 1)
                if expectedPaid > 0:
                    self.assertEqual(chargeLedgerCount, 1)
                expectedPurchasedAfter = max(0, 4 - expectedPaid)
                expectedBonusAfter = 10 - max(0, expectedPaid - 4)
                self.assertEqual(acc["bonusBalance"], expectedBonusAfter)
                self.assertEqual(acc["purchasedBalance"], expectedPurchasedAfter)

                # 模拟报告最终不可交付：原路退回两类余额，且重复退款幂等不双退
                refunded1 = await refundFailedReportDelivery(engine, userId=userId, sessionId=sessionId)
                refunded2 = await refundFailedReportDelivery(engine, userId=userId, sessionId=sessionId)
                self.assertTrue(refunded1)
                self.assertFalse(refunded2)

                async with engine.connect() as conn:
                    accAfterRefund = (await conn.execute(
                        select(userPointAccounts).where(userPointAccounts.c.userId == userId)
                    )).mappings().one()
                self.assertEqual(accAfterRefund["bonusBalance"], 10)
                self.assertEqual(accAfterRefund["purchasedBalance"], 4)
            finally:
                async with engine.begin() as conn:
                    await conn.execute(delete(users).where(users.c.userId == userId))
                await engine.dispose()

        run(exercise())

    def testLastFreeCampaignSlotOnlyAssignedOnceUnderConcurrency(self):
        """全站仅剩 1 个 0 积分限免活动名额时，2 个用户并发争抢最多 1 人成功，另一人收到 409 QUOTE_CHANGED。"""
        async def exercise():
            engine = create_async_engine(environ["BUSINESS_DATABASE_URL"])
            u1, u2 = uuid4(), uuid4()
            p1, p2 = uuid4(), uuid4()
            s1, s2 = uuid4(), uuid4()
            campaignId = uuid4()
            now = datetime.now(timezone.utc)
            try:
                async with engine.begin() as conn:
                    await conn.execute(insert(pointCampaigns).values(
                        campaignId=campaignId,
                        name="并发限免测试",
                        description="仅 1 个名额",
                        discountType="fixedPrice",
                        discountValue=0,
                        startsAt=now - timedelta(minutes=5),
                        endsAt=now + timedelta(hours=1),
                        isEnabled=True,
                        maxUsesPerUser=1,
                        maxTotalUses=1,
                        usedCount=0,
                        version=1,
                    ))
                    for uid, pid, sid in ((u1, p1, s1), (u2, p2, s2)):
                        await conn.execute(insert(users).values(
                            userId=uid, username=f"pt_slot_{uid.hex[:10]}", passwordHash="not-used",
                        ))
                        await initializeUserPointsInTx(conn, userId=uid)
                        await conn.execute(insert(projects).values(
                            projectId=pid, userId=uid, projectName="名额测试",
                            projectDescription="d", techStack="Vue", workContent="w", workResults="r",
                        ))
                        await conn.execute(insert(interviewSessions).values(
                            sessionId=sid, userId=uid, projectId=pid, projectRevision=1,
                            threadId=f"diag-{sid}", snapshot={"projectName": "名额测试"},
                            plan={"topics": []}, status="completed", currentTurnNumber=1, stopReason="natural",
                        ))
                        await conn.execute(insert(interviewTurns).values(
                            turnId=uuid4(), sessionId=sid, turnNumber=1, questionId=uuid4(),
                            topicId="t1", criterionId="frontend.general", questionIntent="main",
                            questionText="问题", answerStatus="answered", answerText="有效回答",
                        ))

                async with engine.connect() as conn:
                    q1 = await buildUnlockQuote(conn, userId=u1, sessionId=s1, now=now)
                    q2 = await buildUnlockQuote(conn, userId=u2, sessionId=s2, now=now)
                self.assertEqual(q1.campaignId, campaignId)
                self.assertEqual(q1.paidPoints, 0)
                self.assertEqual(q2.campaignId, campaignId)

                async def attempt(uid, sid, token):
                    try:
                        ack, _ = await unlockSessionReportInTx(
                            engine, userId=uid, sessionId=sid, quoteToken=token,
                            idempotencyKey=f"slot-{uid.hex[:8]}",
                        )
                        return ("ok", ack.paidPoints)
                    except PointError as err:
                        return (err.code, err.statusCode)

                outcomes = await gather(
                    attempt(u1, s1, q1.quoteToken),
                    attempt(u2, s2, q2.quoteToken),
                )
                okOutcomes = [o for o in outcomes if o[0] == "ok"]
                conflictOutcomes = [o for o in outcomes if o[0] == "QUOTE_CHANGED"]
                self.assertEqual(len(okOutcomes), 1)
                self.assertEqual(len(conflictOutcomes), 1)

                async with engine.connect() as conn:
                    usedCount = await conn.scalar(
                        select(pointCampaigns.c.usedCount).where(pointCampaigns.c.campaignId == campaignId)
                    )
                self.assertEqual(usedCount, 1)
            finally:
                async with engine.begin() as conn:
                    await conn.execute(delete(users).where(users.c.userId.in_([u1, u2])))
                    await conn.execute(delete(pointCampaigns).where(pointCampaigns.c.campaignId == campaignId))
                await engine.dispose()

        run(exercise())

    def testDeletingProjectWhileReportGeneratingRefundsPoints(self):
        """P0 回归：报告生成中删除项目，已扣积分必须在删除同事务退回，余额恢复为 100。"""
        from app.points.pointService import refundUndeliveredReportsForProjectsInTx

        async def exercise():
            engine = create_async_engine(environ["BUSINESS_DATABASE_URL"])
            userId, projectId, sessionId = uuid4(), uuid4(), uuid4()
            try:
                async with engine.begin() as conn:
                    await conn.execute(insert(users).values(
                        userId=userId, username=f"pt_del_{userId.hex[:10]}", passwordHash="x",
                    ))
                    await initializeUserPointsInTx(conn, userId=userId)
                    await conn.execute(insert(projects).values(
                        projectId=projectId, userId=userId, projectName="待删项目",
                        projectDescription="d", techStack="Vue", workContent="w", workResults="r",
                    ))
                    await conn.execute(insert(interviewSessions).values(
                        sessionId=sessionId, userId=userId, projectId=projectId, projectRevision=1,
                        threadId=f"diag-{sessionId}", snapshot={"projectName": "待删项目"},
                        plan={"topics": []}, status="completed", currentTurnNumber=1, stopReason="natural",
                    ))
                    await conn.execute(insert(interviewTurns).values(
                        turnId=uuid4(), sessionId=sessionId, turnNumber=1, questionId=uuid4(),
                        topicId="t1", criterionId="frontend.general", questionIntent="main",
                        questionText="问题", answerStatus="answered", answerText="有效回答",
                    ))

                statusBefore = await getSessionReportStatus(engine, userId=userId, sessionId=sessionId)
                await unlockSessionReportInTx(
                    engine, userId=userId, sessionId=sessionId,
                    quoteToken=statusBefore.quote.quoteToken, idempotencyKey=f"del-unlock-{uuid4().hex[:8]}",
                )

                # 报告尚未落库时删除项目：同事务先退分再删项目
                async with engine.begin() as conn:
                    refunded = await refundUndeliveredReportsForProjectsInTx(
                        conn, userId=userId, projectIds=[projectId],
                    )
                    await conn.execute(delete(projects).where(projects.c.projectId == projectId))
                self.assertEqual(refunded, 1)

                async with engine.connect() as conn:
                    acc = (await conn.execute(
                        select(userPointAccounts).where(userPointAccounts.c.userId == userId)
                    )).mappings().one()
                self.assertEqual(acc["bonusBalance"], 100)
                self.assertEqual(acc["purchasedBalance"], 0)
            finally:
                async with engine.begin() as conn:
                    await conn.execute(delete(users).where(users.c.userId == userId))
                await engine.dispose()

        run(exercise())

    def testTransientRefundDbOutageRetriesAndRecoversWithoutSticking(self):
        """P0 回归：报告生成失败且退款时数据库短暂不可用，重试退避后成功退分且任务不卡死在 running。"""
        from app.interview.interviewTables import sessionOperations
        from app.interview.reportWorker import executeReportOperation

        async def exercise():
            engine = create_async_engine(environ["BUSINESS_DATABASE_URL"])
            userId, projectId, sessionId = uuid4(), uuid4(), uuid4()
            try:
                async with engine.begin() as conn:
                    await conn.execute(insert(users).values(
                        userId=userId, username=f"pt_rtr_{userId.hex[:10]}", passwordHash="x",
                    ))
                    await initializeUserPointsInTx(conn, userId=userId)
                    await conn.execute(insert(projects).values(
                        projectId=projectId, userId=userId, projectName="退款重试项目",
                        projectDescription="d", techStack="Vue", workContent="w", workResults="r",
                    ))
                    await conn.execute(insert(interviewSessions).values(
                        sessionId=sessionId, userId=userId, projectId=projectId, projectRevision=1,
                        threadId=f"diag-{sessionId}", snapshot={"projectName": "退款重试项目"},
                        plan={"topics": []}, status="completed", currentTurnNumber=1, stopReason="natural",
                    ))
                    await conn.execute(insert(interviewTurns).values(
                        turnId=uuid4(), sessionId=sessionId, turnNumber=1, questionId=uuid4(),
                        topicId="t1", criterionId="frontend.general", questionIntent="main",
                        questionText="问题", answerStatus="answered", answerText="有效回答",
                    ))

                statusBefore = await getSessionReportStatus(engine, userId=userId, sessionId=sessionId)
                ack, _ = await unlockSessionReportInTx(
                    engine, userId=userId, sessionId=sessionId,
                    quoteToken=statusBefore.quote.quoteToken, idempotencyKey=f"rtr-unlock-{uuid4().hex[:8]}",
                )

                refundAttempts = 0
                realRefund = refundFailedReportDelivery

                async def flakyRefund(*args, **kwargs):
                    nonlocal refundAttempts
                    refundAttempts += 1
                    if refundAttempts <= 2:
                        raise RuntimeError("transient db outage")
                    return await realRefund(*args, **kwargs)

                with (
                    patch("app.interview.reportWorker.generateOrLoadSessionReport", side_effect=RuntimeError("boom")),
                    patch("app.interview.reportWorker.refundFailedReportDelivery", side_effect=flakyRefund),
                ):
                    await executeReportOperation(
                        engine, userId=userId, sessionId=sessionId, operationId=ack.operationId,
                        refundRetryDelays=(0.01, 0.01, 0.01),
                    )

                self.assertEqual(refundAttempts, 3)
                async with engine.connect() as conn:
                    acc = (await conn.execute(
                        select(userPointAccounts).where(userPointAccounts.c.userId == userId)
                    )).mappings().one()
                    opStatus = await conn.scalar(
                        select(sessionOperations.c.status).where(sessionOperations.c.operationId == ack.operationId)
                    )
                self.assertEqual(acc["bonusBalance"], 100)
                self.assertEqual(opStatus, "failed")
            finally:
                async with engine.begin() as conn:
                    await conn.execute(delete(users).where(users.c.userId == userId))
                await engine.dispose()

        run(exercise())

    def testLegacyFreeReportFailureRemainsFreeAndFailedReplayReturnsClean409(self):
        """P1 回归：旧版免费报告失败后保持免费不收费；付费退款后重放原幂等键返回 409 而不触发唯一约束异常。"""
        async def exercise():
            engine = create_async_engine(environ["BUSINESS_DATABASE_URL"])
            userId, projectId, legacySid, paidSid = uuid4(), uuid4(), uuid4(), uuid4()
            try:
                async with engine.begin() as conn:
                    await conn.execute(insert(users).values(
                        userId=userId, username=f"pt_p1_{userId.hex[:10]}", passwordHash="x",
                    ))
                    await initializeUserPointsInTx(conn, userId=userId)
                    await conn.execute(insert(projects).values(
                        projectId=projectId, userId=userId, projectName="P1回归项目",
                        projectDescription="d", techStack="Vue", workContent="w", workResults="r",
                    ))
                    for sid in (legacySid, paidSid):
                        await conn.execute(insert(interviewSessions).values(
                            sessionId=sid, userId=userId, projectId=projectId, projectRevision=1,
                            threadId=f"diag-{sid}", snapshot={"projectName": "P1回归项目"},
                            plan={"topics": []}, status="completed", currentTurnNumber=1, stopReason="natural",
                        ))
                        await conn.execute(insert(interviewTurns).values(
                            turnId=uuid4(), sessionId=sid, turnNumber=1, questionId=uuid4(),
                            topicId="t1", criterionId="frontend.general", questionIntent="main",
                            questionText="问题", answerStatus="answered", answerText="有效回答",
                        ))
                    # 写入旧版免费权益
                    await conn.execute(insert(reportUnlocks).values(
                        unlockId=uuid4(), sessionId=legacySid, userId=userId,
                        entitlementSource="legacyMigration", basePoints=0, discountPoints=0,
                        paidPoints=0, bonusUsed=0, purchasedUsed=0,
                    ))

                # 1. 旧版免费报告生成失败后，仍保持 legacyReadyToGenerate，再次发起仍 0 积分免费
                legacyAck, _ = await unlockSessionReportInTx(
                    engine, userId=userId, sessionId=legacySid, quoteToken=None,
                    idempotencyKey=f"legacy-1-{uuid4().hex[:8]}",
                )
                await refundFailedReportDelivery(
                    engine, userId=userId, sessionId=legacySid, operationId=legacyAck.operationId,
                )
                legacyStatus = await getSessionReportStatus(engine, userId=userId, sessionId=legacySid)
                self.assertEqual(legacyStatus.status, "legacyReadyToGenerate")
                legacyAck2, _ = await unlockSessionReportInTx(
                    engine, userId=userId, sessionId=legacySid, quoteToken=None,
                    idempotencyKey=f"legacy-2-{uuid4().hex[:8]}",
                )
                self.assertEqual(legacyAck2.paidPoints, 0)
                self.assertEqual(legacyAck2.remainingBalance, 100)

                # 2. 付费报告退款后，重放原解锁幂等键返回干净的 409 REPORT_DELIVERY_FAILED（不触发 DB 唯一约束错误）
                paidStatus = await getSessionReportStatus(engine, userId=userId, sessionId=paidSid)
                origKey = f"paid-orig-{uuid4().hex[:8]}"
                origToken = paidStatus.quote.quoteToken
                paidAck, _ = await unlockSessionReportInTx(
                    engine, userId=userId, sessionId=paidSid, quoteToken=origToken, idempotencyKey=origKey,
                )
                await refundFailedReportDelivery(
                    engine, userId=userId, sessionId=paidSid, operationId=paidAck.operationId,
                )
                with self.assertRaises(PointError) as raised:
                    await unlockSessionReportInTx(
                        engine, userId=userId, sessionId=paidSid, quoteToken=origToken, idempotencyKey=origKey,
                    )
                self.assertEqual(raised.exception.statusCode, 409)
                self.assertEqual(raised.exception.code, "REPORT_DELIVERY_FAILED")
                self.assertEqual(raised.exception.extra.get("refundedPoints"), paidStatus.quote.paidPoints)

                # 3. 即使随后新一轮解锁已成功并交付报告，重放旧失败幂等键 origKey 仍必须返回 409 而不能串返回新一轮的 ready
                from app.interview.interviewTables import diagnosisReports
                reStatus = await getSessionReportStatus(engine, userId=userId, sessionId=paidSid)
                await unlockSessionReportInTx(
                    engine, userId=userId, sessionId=paidSid, quoteToken=reStatus.quote.quoteToken,
                    idempotencyKey=f"paid-new-{uuid4().hex[:8]}",
                )
                async with engine.begin() as conn:
                    await conn.execute(insert(diagnosisReports).values(
                        reportId=uuid4(), sessionId=paidSid, userId=userId, projectId=projectId,
                        projectRevision=1, rubricVersion="frontend-v1", seniorityBand="mid_2_5",
                        reportMode="full", coverageStatus="adequate",
                        projectSnapshot={"projectName": "P1回归项目", "techStack": "Vue", "answeredCount": 1, "skippedCount": 0, "totalTurns": 1},
                        summary={"overallGrade": "good", "gradeReason": "ok", "headline": "h", "overallSummary": "s", "coverageNote": "c", "strengths": [], "riskGaps": [], "nextActions": [], "actionPlan": []},
                        findings=[],
                    ))
                with self.assertRaises(PointError) as replayAfterReady:
                    await unlockSessionReportInTx(
                        engine, userId=userId, sessionId=paidSid, quoteToken=origToken, idempotencyKey=origKey,
                    )
                self.assertEqual(replayAfterReady.exception.statusCode, 409)
                self.assertEqual(replayAfterReady.exception.code, "REPORT_DELIVERY_FAILED")
            finally:
                async with engine.begin() as conn:
                    await conn.execute(delete(users).where(users.c.userId == userId))
                await engine.dispose()

        run(exercise())

    def testDeletingDeliveredProjectPreservesCampaignPerUserLimit(self):
        """P1-1 回归：删除已交付报告的项目后，个人活动已用次数保留不归零，不能绕过 maxUsesPerUser。"""
        async def exercise():
            from sqlalchemy import delete, insert, select
            from app.auth.authTables import users
            from app.interview.interviewTables import diagnosisReports, interviewSessions, interviewTurns
            from app.interview.reportWorker import getSessionReportStatus
            from app.points.pointService import (
                initializeUserPointsInTx, refundUndeliveredReportsForProjectsInTx, unlockSessionReportInTx,
            )
            from app.points.pointTables import pointCampaigns, reportUnlocks
            from app.projects.projectTables import projects
            engine = create_async_engine(environ["BUSINESS_DATABASE_URL"])
            userId, project1, project2 = uuid4(), uuid4(), uuid4()
            sid1, sid2, campaignId = uuid4(), uuid4(), uuid4()
            now = datetime.now(timezone.utc)
            try:
                async with engine.begin() as conn:
                    await conn.execute(insert(users).values(
                        userId=userId, username=f"pt_cap_{userId.hex[:10]}", passwordHash="x",
                    ))
                    await initializeUserPointsInTx(conn, userId=userId)
                    await conn.execute(insert(pointCampaigns).values(
                        campaignId=campaignId, name="每人限1次0积分体验", description="回归测试",
                        discountType="fixedPrice", discountValue=0,
                        startsAt=now - timedelta(minutes=5), endsAt=now + timedelta(hours=1),
                        isEnabled=True, maxUsesPerUser=1, maxTotalUses=10, usedCount=0, version=1,
                    ))
                    for pid, sid, pname in ((project1, sid1, "项目A"), (project2, sid2, "项目B")):
                        await conn.execute(insert(projects).values(
                            projectId=pid, userId=userId, projectName=pname,
                            projectDescription="d", techStack="Vue", workContent="w", workResults="r",
                        ))
                        await conn.execute(insert(interviewSessions).values(
                            sessionId=sid, userId=userId, projectId=pid, projectRevision=1,
                            threadId=f"diag-{sid}", snapshot={"projectName": pname},
                            plan={"topics": []}, status="completed", currentTurnNumber=1, stopReason="natural",
                        ))
                        await conn.execute(insert(interviewTurns).values(
                            turnId=uuid4(), sessionId=sid, turnNumber=1, questionId=uuid4(),
                            topicId="t1", criterionId="frontend.general", questionIntent="main",
                            questionText="问题", answerStatus="answered", answerText="有效回答",
                        ))

                # 1. 解锁项目 A（命中每人限 1 次 0 积分活动）并落库报告
                st1 = await getSessionReportStatus(engine, userId=userId, sessionId=sid1)
                self.assertEqual(st1.quote.campaignId, campaignId)
                self.assertEqual(st1.quote.paidPoints, 0)
                await unlockSessionReportInTx(
                    engine, userId=userId, sessionId=sid1, quoteToken=st1.quote.quoteToken,
                    idempotencyKey=f"cap-1-{uuid4().hex[:8]}",
                )
                async with engine.begin() as conn:
                    await conn.execute(insert(diagnosisReports).values(
                        reportId=uuid4(), sessionId=sid1, userId=userId, projectId=project1,
                        projectRevision=1, rubricVersion="frontend-v1", seniorityBand="mid_2_5",
                        reportMode="full", coverageStatus="adequate",
                        projectSnapshot={"projectName": "项目A", "techStack": "Vue", "answeredCount": 1, "skippedCount": 0, "totalTurns": 1},
                        summary={"overallGrade": "good", "gradeReason": "ok", "headline": "h", "overallSummary": "s", "coverageNote": "c", "strengths": [], "riskGaps": [], "nextActions": [], "actionPlan": []},
                        findings=[],
                    ))

                # 2. 删除项目 A（报告已交付，不应退回活动名额，且 reportUnlocks 应保留 sessionId=NULL）
                async with engine.begin() as conn:
                    refunded = await refundUndeliveredReportsForProjectsInTx(conn, userId=userId, projectIds=[project1])
                    self.assertEqual(refunded, 0)
                    await conn.execute(delete(projects).where(projects.c.projectId == project1))

                async with engine.connect() as conn:
                    keptUnlock = (await conn.execute(
                        select(reportUnlocks).where(
                            reportUnlocks.c.userId == userId,
                            reportUnlocks.c.campaignId == campaignId,
                        )
                    )).mappings().one_or_none()
                    self.assertIsNotNone(keptUnlock)
                    self.assertIsNone(keptUnlock["sessionId"])
                    self.assertIsNone(keptUnlock["refundedAt"])

                # 3. 再给项目 B 报价：个人 1 次限额已用尽，不能再次享受该 0 积分活动
                st2 = await getSessionReportStatus(engine, userId=userId, sessionId=sid2)
                self.assertNotEqual(st2.quote.campaignId, campaignId)
                self.assertGreater(st2.quote.paidPoints, 0)
            finally:
                async with engine.begin() as conn:
                    await conn.execute(delete(users).where(users.c.userId == userId))
                    await conn.execute(delete(pointCampaigns).where(pointCampaigns.c.campaignId == campaignId))
                await engine.dispose()

        run(exercise())

    def testStaleWorkerCannotPersistAfterRefundAndActiveLeaseNotReclaimed(self):
        """P0-1 回归：租约有效期内巡检不会重复抢占；退分后滞后 Worker 无法落库报告（交付与退分严格互斥）。"""
        async def exercise():
            from sqlalchemy import delete, insert, select
            from app.auth.authTables import users
            from app.interview.interviewTables import diagnosisReports, interviewSessions, interviewTurns
            from app.interview.reportService import generateOrLoadSessionReport
            from app.interview.reportWorker import (
                getSessionReportStatus, inFlightOperationIds, recoverPendingReportTasks,
            )
            from app.interview.sessionService import SessionError
            from app.points.pointService import (
                initializeUserPointsInTx, refundFailedReportDelivery, unlockSessionReportInTx,
            )
            from app.projects.projectTables import projects
            engine = create_async_engine(environ["BUSINESS_DATABASE_URL"])
            userId, projectId, sessionId = uuid4(), uuid4(), uuid4()
            try:
                async with engine.begin() as conn:
                    await conn.execute(insert(users).values(
                        userId=userId, username=f"pt_mutex_{userId.hex[:10]}", passwordHash="x",
                    ))
                    await initializeUserPointsInTx(conn, userId=userId)
                    await conn.execute(insert(projects).values(
                        projectId=projectId, userId=userId, projectName="互斥项目",
                        projectDescription="d", techStack="Vue", workContent="w", workResults="r",
                    ))
                    await conn.execute(insert(interviewSessions).values(
                        sessionId=sessionId, userId=userId, projectId=projectId, projectRevision=1,
                        threadId=f"diag-{sessionId}", snapshot={"projectName": "互斥项目"},
                        plan={"topics": []}, status="completed", currentTurnNumber=1, stopReason="natural",
                    ))
                    await conn.execute(insert(interviewTurns).values(
                        turnId=uuid4(), sessionId=sessionId, turnNumber=1, questionId=uuid4(),
                        topicId="t1", criterionId="frontend.general", questionIntent="main",
                        questionText="问题", answerStatus="answered", answerText="有效回答",
                    ))

                st = await getSessionReportStatus(engine, userId=userId, sessionId=sessionId)
                ack, _ = await unlockSessionReportInTx(
                    engine, userId=userId, sessionId=sessionId, quoteToken=st.quote.quoteToken,
                    idempotencyKey=f"mutex-{uuid4().hex[:8]}",
                )

                # 模拟另一 Worker 巡检：即使本地 inFlightOperationIds 无此任务，只要租约未过期也绝不重复拉起
                inFlightOperationIds.discard(ack.operationId)
                reclaimed = await recoverPendingReportTasks(engine, includeFresh=False)
                self.assertEqual(reclaimed, 0)

                # 模拟租约过期后新代次任务接管（generation=2），旧代次任务（generation=1）绝不允许抢先落库报告
                from app.interview.interviewTables import sessionOperations
                async with engine.begin() as conn:
                    await conn.execute(insert(sessionOperations).values(
                        operationId=uuid4(), sessionId=sessionId, userId=userId,
                        idempotencyKey=f"mutex-gen2-{uuid4().hex[:8]}", commandType="generateReport",
                        requestHash="gen2", status="running", generation=2,
                        leaseUntil=datetime.now(timezone.utc) + timedelta(seconds=120),
                    ))
                with self.assertRaises(SessionError) as supersededErr:
                    await generateOrLoadSessionReport(
                        engine,
                        userId=userId,
                        sessionId=sessionId,
                        requireActiveUnlock=True,
                        operationId=ack.operationId,
                        opGeneration=1,
                    )
                self.assertEqual(supersededErr.exception.code, "REPORT_OPERATION_SUPERSEDED")

                # 模拟任务已退分（传入最新代次 None 以模拟退分完成）
                refunded = await refundFailedReportDelivery(
                    engine, userId=userId, sessionId=sessionId, operationId=None,
                )
                self.assertTrue(refunded)

                # 滞后 Worker 此时尝试落库报告必须被拒绝，且 diagnosisReports 仍为空
                with self.assertRaises(SessionError) as raised:
                    await generateOrLoadSessionReport(
                        engine,
                        userId=userId,
                        sessionId=sessionId,
                        requireActiveUnlock=True,
                        operationId=ack.operationId,
                        opGeneration=1,
                    )
                self.assertEqual(raised.exception.code, "REPORT_UNLOCK_REVOKED")

                async with engine.connect() as conn:
                    stored = await conn.scalar(
                        select(diagnosisReports.c.reportId).where(diagnosisReports.c.sessionId == sessionId)
                    )
                    self.assertIsNone(stored)
            finally:
                async with engine.begin() as conn:
                    await conn.execute(delete(users).where(users.c.userId == userId))
                await engine.dispose()

        run(exercise())

    def testRetryReplayAfterFailureReturns409AndRetryQuotaScopedToCurrentUnlock(self):
        """P1-3 回归：重试失败后重放原幂等键返回 409 REPORT_RETRY_FAILED，且重试额度仅按当前解锁周期计数。"""
        async def exercise():
            from sqlalchemy import delete, insert, update
            from app.auth.authTables import users
            from app.interview.interviewTables import (
                diagnosisReports, interviewSessions, interviewTurns, sessionOperations,
            )
            from app.interview.reportWorker import (
                getSessionReportStatus, maxReportRetryAttempts, retryReportOperationInTx,
            )
            from app.points.pointService import (
                PointError, initializeUserPointsInTx, refundFailedReportDelivery, unlockSessionReportInTx,
            )
            from app.projects.projectTables import projects
            engine = create_async_engine(environ["BUSINESS_DATABASE_URL"])
            userId, projectId, sessionId = uuid4(), uuid4(), uuid4()
            try:
                async with engine.begin() as conn:
                    await conn.execute(insert(users).values(
                        userId=userId, username=f"pt_rty_{userId.hex[:10]}", passwordHash="x",
                    ))
                    await initializeUserPointsInTx(conn, userId=userId)
                    await conn.execute(insert(projects).values(
                        projectId=projectId, userId=userId, projectName="重试回归项目",
                        projectDescription="d", techStack="Vue", workContent="w", workResults="r",
                    ))
                    await conn.execute(insert(interviewSessions).values(
                        sessionId=sessionId, userId=userId, projectId=projectId, projectRevision=1,
                        threadId=f"diag-{sessionId}", snapshot={"projectName": "重试回归项目"},
                        plan={"topics": []}, status="completed", currentTurnNumber=1, stopReason="natural",
                    ))
                    await conn.execute(insert(interviewTurns).values(
                        turnId=uuid4(), sessionId=sessionId, turnNumber=1, questionId=uuid4(),
                        topicId="t1", criterionId="frontend.general", questionIntent="main",
                        questionText="问题", answerStatus="answered", answerText="有效回答",
                    ))

                # 第 1 次解锁失败退款（历史失败记录不应扣减第 2 次解锁的重试额度）
                st1 = await getSessionReportStatus(engine, userId=userId, sessionId=sessionId)
                ack1, _ = await unlockSessionReportInTx(
                    engine, userId=userId, sessionId=sessionId, quoteToken=st1.quote.quoteToken,
                    idempotencyKey=f"rty-u1-{uuid4().hex[:8]}",
                )
                await refundFailedReportDelivery(
                    engine, userId=userId, sessionId=sessionId, operationId=ack1.operationId,
                )

                # 第 2 次重新解锁并落库简版报告
                st2 = await getSessionReportStatus(engine, userId=userId, sessionId=sessionId)
                ack2, _ = await unlockSessionReportInTx(
                    engine, userId=userId, sessionId=sessionId, quoteToken=st2.quote.quoteToken,
                    idempotencyKey=f"rty-u2-{uuid4().hex[:8]}",
                )
                async with engine.begin() as conn:
                    await conn.execute(
                        update(sessionOperations)
                        .where(sessionOperations.c.operationId == ack2.operationId)
                        .values(status="succeeded", leaseUntil=None)
                    )
                    await conn.execute(insert(diagnosisReports).values(
                        reportId=uuid4(), sessionId=sessionId, userId=userId, projectId=projectId,
                        projectRevision=1, rubricVersion="frontend-v1", seniorityBand="mid_2_5",
                        reportMode="fallback", coverageStatus="adequate",
                        projectSnapshot={"projectName": "重试回归项目", "techStack": "Vue", "answeredCount": 1, "skippedCount": 0, "totalTurns": 1},
                        summary={"overallGrade": "good", "gradeReason": "ok", "headline": "h", "overallSummary": "s", "coverageNote": "c", "strengths": [], "riskGaps": [], "nextActions": [], "actionPlan": []},
                        findings=[],
                    ))

                # 连续发起满额重试并标失败：第 1 次失败后重放同键必须返回 409 REPORT_RETRY_FAILED，且完整享有 maxReportRetryAttempts 次重试
                firstRetryKey = f"retry-1-{uuid4().hex[:8]}"
                for idx in range(maxReportRetryAttempts):
                    key = firstRetryKey if idx == 0 else f"retry-{idx + 1}-{uuid4().hex[:8]}"
                    rAck, shouldDispatch, isUpgrade = await retryReportOperationInTx(
                        engine, userId=userId, sessionId=sessionId, idempotencyKey=key,
                    )
                    self.assertTrue(shouldDispatch)
                    self.assertTrue(isUpgrade)
                    async with engine.begin() as conn:
                        await conn.execute(
                            update(sessionOperations)
                            .where(sessionOperations.c.operationId == rAck.operationId)
                            .values(status="failed", leaseUntil=None, errorCode="REPORT_RETRY_FAILED")
                        )

                # 重放已失败的 firstRetryKey 绝不能误报 status="ready"
                with self.assertRaises(PointError) as replayErr:
                    await retryReportOperationInTx(
                        engine, userId=userId, sessionId=sessionId, idempotencyKey=firstRetryKey,
                    )
                self.assertEqual(replayErr.exception.statusCode, 409)
                self.assertEqual(replayErr.exception.code, "REPORT_RETRY_FAILED")

                # 超过 maxReportRetryAttempts 次后才触发 REPORT_RETRY_LIMIT
                with self.assertRaises(PointError) as limitErr:
                    await retryReportOperationInTx(
                        engine, userId=userId, sessionId=sessionId, idempotencyKey=f"retry-over-{uuid4().hex[:8]}",
                    )
                self.assertEqual(limitErr.exception.code, "REPORT_RETRY_LIMIT")
            finally:
                async with engine.begin() as conn:
                    await conn.execute(delete(users).where(users.c.userId == userId))
                await engine.dispose()

        run(exercise())

    def testStaleOperationCannotRefundNewUnlockAndPendingRefundSkipsRegeneration(self):
        """P1 回归：旧代次任务不能误退新一轮解锁积分；待退分任务巡检直接走纯退分不重跑模型。"""
        async def exercise():
            from asyncio import gather
            from sqlalchemy import delete, insert, select, update
            from app.auth.authTables import users
            from app.interview.interviewTables import interviewSessions, interviewTurns, sessionOperations
            from app.interview.reportWorker import (
                activeReportTasks, getSessionReportStatus, pendingRefundOperationIds, recoverPendingReportTasks,
            )
            from app.points.pointService import (
                initializeUserPointsInTx, refundFailedReportDelivery, unlockSessionReportInTx,
            )
            from app.points.pointTables import reportUnlocks, userPointAccounts
            from app.projects.projectTables import projects

            engine = create_async_engine(environ["BUSINESS_DATABASE_URL"])
            userId, projectId, sessionId = uuid4(), uuid4(), uuid4()
            try:
                async with engine.begin() as conn:
                    await conn.execute(insert(users).values(
                        userId=userId, username=f"pt_gen_{userId.hex[:10]}", passwordHash="x",
                    ))
                    await initializeUserPointsInTx(conn, userId=userId)
                    await conn.execute(insert(projects).values(
                        projectId=projectId, userId=userId, projectName="代次保护项目",
                        projectDescription="d", techStack="Vue", workContent="w", workResults="r",
                    ))
                    await conn.execute(insert(interviewSessions).values(
                        sessionId=sessionId, userId=userId, projectId=projectId, projectRevision=1,
                        threadId=f"diag-{sessionId}", snapshot={"projectName": "代次保护项目"},
                        plan={"topics": []}, status="completed", currentTurnNumber=1, stopReason="natural",
                    ))
                    await conn.execute(insert(interviewTurns).values(
                        turnId=uuid4(), sessionId=sessionId, turnNumber=1, questionId=uuid4(),
                        topicId="t1", criterionId="frontend.general", questionIntent="main",
                        questionText="问题", answerStatus="answered", answerText="有效回答",
                    ))

                # 第 1 轮解锁并退款，随后第 2 轮重新解锁（余额 90）
                st1 = await getSessionReportStatus(engine, userId=userId, sessionId=sessionId)
                ack1, _ = await unlockSessionReportInTx(
                    engine, userId=userId, sessionId=sessionId, quoteToken=st1.quote.quoteToken,
                    idempotencyKey=f"gen-1-{uuid4().hex[:8]}",
                )
                await refundFailedReportDelivery(
                    engine, userId=userId, sessionId=sessionId, operationId=ack1.operationId,
                )
                st2 = await getSessionReportStatus(engine, userId=userId, sessionId=sessionId)
                ack2, _ = await unlockSessionReportInTx(
                    engine, userId=userId, sessionId=sessionId, quoteToken=st2.quote.quoteToken,
                    idempotencyKey=f"gen-2-{uuid4().hex[:8]}",
                )
                self.assertEqual(ack2.remainingBalance, 90)

                # 模拟旧任务 ack1 延迟触发退分（即便强行仍在 running 态），也绝不能退掉 ack2 的积分
                async with engine.begin() as conn:
                    await conn.execute(
                        update(sessionOperations)
                        .where(sessionOperations.c.operationId == ack1.operationId)
                        .values(status="running")
                    )
                staleRefunded = await refundFailedReportDelivery(
                    engine, userId=userId, sessionId=sessionId, operationId=ack1.operationId,
                )
                self.assertFalse(staleRefunded)
                async with engine.connect() as conn:
                    bal = await conn.scalar(
                        select(userPointAccounts.c.bonusBalance).where(userPointAccounts.c.userId == userId)
                    )
                    unlockRow = (await conn.execute(
                        select(reportUnlocks).where(reportUnlocks.c.sessionId == sessionId)
                    )).mappings().one()
                self.assertEqual(bal, 90)
                self.assertIsNone(unlockRow["refundedAt"])

                # 2. 模拟 ack2 写入持久化 PENDING_REFUND 后进程重启（内存 pendingRefundOperationIds 为空），启动恢复仍直走纯退分而不调用生成函数
                async with engine.begin() as conn:
                    await conn.execute(
                        update(sessionOperations)
                        .where(sessionOperations.c.operationId == ack2.operationId)
                        .values(errorCode="PENDING_REFUND")
                    )
                pendingRefundOperationIds.clear()
                with patch("app.interview.reportWorker.generateOrLoadSessionReport", side_effect=AssertionError("重启后待退分任务不应重新生成报告")):
                    dispatched = await recoverPendingReportTasks(engine, includeFresh=True)
                    self.assertEqual(dispatched, 1)
                    if activeReportTasks:
                        await gather(*list(activeReportTasks))

                async with engine.connect() as conn:
                    balAfter = await conn.scalar(
                        select(userPointAccounts.c.bonusBalance).where(userPointAccounts.c.userId == userId)
                    )
                    op2Status = await conn.scalar(
                        select(sessionOperations.c.status).where(sessionOperations.c.operationId == ack2.operationId)
                    )
                self.assertEqual(balAfter, 100)
                self.assertEqual(op2Status, "failed")
            finally:
                pendingRefundOperationIds.clear()
                async with engine.begin() as conn:
                    await conn.execute(delete(users).where(users.c.userId == userId))
                await engine.dispose()

        run(exercise())

    def testActionReconcilesCheckpointAfterCrashAndGatewayCarriesFailedUsage(self):
        """P1 回归：答题租约过期且图已推进时重发同幂等键直接补齐投影不重跑图；网关失败异常携带已消耗 Token 明细。"""
        async def exercise():
            from types import SimpleNamespace
            from pydantic import BaseModel
            from sqlalchemy import delete, insert, select
            from app.auth.authTables import users
            from app.interview.interviewTables import interviewSessions, interviewTurns, sessionOperations
            from app.interview.modelGateway import (
                NonRetryableGatewayError, RawModelReply, invokeStructuredModel,
            )
            from app.interview.sessionModels import SessionActionInput
            from app.interview.sessionService import hashPayload, submitSessionAction
            from app.projects.projectTables import projects

            # 1. 验证模型网关最终失败时，GatewayError 携带全部失败尝试的 Token 明细
            class DummyDraft(BaseModel):
                value: int

            async def invalidJsonInvoker(_instruction, _payload, _draftType):
                return RawModelReply(content="{not-json", modelName="test-model", promptTokens=120, completionTokens=45)

            with self.assertRaises(NonRetryableGatewayError) as gwErr:
                await invokeStructuredModel(
                    nodeName="testNode",
                    instruction="inst",
                    payload="{}",
                    draftType=DummyDraft,
                    rawInvoker=invalidJsonInvoker,
                )
            self.assertEqual(len(gwErr.exception.usageEvents), 2)
            self.assertEqual(gwErr.exception.usageEvents[0].promptTokens, 120)
            self.assertEqual(gwErr.exception.usageEvents[0].completionTokens, 45)
            self.assertEqual(gwErr.exception.usageEvents[0].status, "schemaValidation")

            # 2. 验证答题阶段 B 已推进图但阶段 C 前崩溃：同幂等键重发自动对账检查点并补齐业务库，不二次调用 ainvoke
            engine = create_async_engine(environ["BUSINESS_DATABASE_URL"])
            userId, projectId, sessionId = uuid4(), uuid4(), uuid4()
            q1Id, q2Id = uuid4(), uuid4()
            now = datetime.now(timezone.utc)
            idemKey = f"crash-rec-{uuid4().hex[:8]}"
            payload = SessionActionInput(
                action="answer",
                expectedVersion=2,
                idempotencyKey=idemKey,
                questionId=q1Id,
                answerText="我通过虚拟列表加切片渲染将长列表帧率稳定在 60fps。",
            )
            reqHash = hashPayload(payload.model_dump(mode="json"))

            class FakeGraph:
                def __init__(self):
                    self.ainvokeCalls = 0

                async def ainvoke(self, *_args, **_kwargs):
                    self.ainvokeCalls += 1
                    raise AssertionError("图已推进，对账恢复不应重复调用 ainvoke")

                async def aget_state(self, _config):
                    return SimpleNamespace(
                        next=("waitForAction",),
                        values={
                            "limits": {"maxQuestions": 8},
                            "topics": [],
                            "turnNumber": 2,
                            "pendingQuestion": {
                                "turnNumber": 2,
                                "questionId": str(q2Id),
                                "topicId": "t1",
                                "claimId": None,
                                "criterionId": "frontend.general",
                                "topicName": "虚拟列表与渲染优化",
                                "targetAngle": "boundary",
                                "effectiveBand": "mid_2_5",
                                "intent": "followup",
                                "text": "你如何处理不定高行高的滚动锚点抖动？",
                            },
                            "lastEvaluation": {"verdict": "partial", "confidence": "medium"},
                            "lastUsageEvents": [],
                            "topicSummaryNote": None,
                        },
                    )

            try:
                async with engine.begin() as conn:
                    await conn.execute(insert(users).values(
                        userId=userId, username=f"pt_rec_{userId.hex[:10]}", passwordHash="x",
                    ))
                    await conn.execute(insert(projects).values(
                        projectId=projectId, userId=userId, projectName="中断对账项目",
                        projectDescription="d", techStack="Vue", workContent="w", workResults="r",
                    ))
                    await conn.execute(insert(interviewSessions).values(
                        sessionId=sessionId, userId=userId, projectId=projectId, projectRevision=1,
                        threadId=f"diag-{sessionId}", snapshot={"projectName": "中断对账项目"},
                        plan={"topics": []}, status="awaitingAnswer",
                        currentQuestionId=q1Id, currentTurnNumber=1, version=2,
                    ))
                    await conn.execute(insert(interviewTurns).values(
                        turnId=uuid4(), sessionId=sessionId, turnNumber=1, questionId=q1Id,
                        topicId="t1", criterionId="frontend.general", questionIntent="main",
                        questionText="第1题", answerStatus="pending",
                    ))
                    # 写入一条租约已过期的 running 操作，模拟进程在图推进后、业务库落库前退出
                    await conn.execute(insert(sessionOperations).values(
                        operationId=uuid4(), sessionId=sessionId, userId=userId,
                        idempotencyKey=idemKey, commandType="answer", requestHash=reqHash,
                        status="running", generation=3, leaseUntil=now - timedelta(seconds=30),
                    ))

                fakeGraph = FakeGraph()
                view = await submitSessionAction(
                    engine, fakeGraph, userId=userId, sessionId=sessionId, payload=payload,
                )
                self.assertEqual(fakeGraph.ainvokeCalls, 0)
                self.assertEqual(view.currentTurnNumber, 2)
                self.assertEqual(view.pendingQuestion.questionId, q2Id)
                async with engine.connect() as conn:
                    opStatus = await conn.scalar(
                        select(sessionOperations.c.status).where(
                            sessionOperations.c.sessionId == sessionId,
                            sessionOperations.c.idempotencyKey == idemKey,
                        )
                    )
                self.assertEqual(opStatus, "succeeded")

                # 3. 验证相同 recordId 重复写账（模拟提交回包丢失重试）严格幂等，18 Token 绝不变成 36 Token
                from app.interview.interviewTables import usageRecords
                from app.interview.usageTracker import recordUsageEvents
                fixedRecordId = uuid4()
                event = {
                    "recordId": fixedRecordId,
                    "nodeName": "projectParse",
                    "attemptNumber": 1,
                    "modelName": "test-model",
                    "promptTokens": 10,
                    "completionTokens": 8,
                    "status": "succeeded",
                }
                for _ in range(2):
                    async with engine.begin() as conn:
                        await recordUsageEvents(conn, userId=userId, events=[event])
                async with engine.connect() as conn:
                    rows = (await conn.execute(
                        select(usageRecords.c.totalTokens).where(usageRecords.c.recordId == fixedRecordId)
                    )).all()
                self.assertEqual(len(rows), 1)
                self.assertEqual(rows[0][0], 18)
            finally:
                async with engine.begin() as conn:
                    await conn.execute(delete(users).where(users.c.userId == userId))
                await engine.dispose()

        run(exercise())
