"""报告只读状态机、持久化报告生成执行器、重启恢复与最终失败自动退分服务。"""

from asyncio import CancelledError, Task, create_task, sleep
from datetime import datetime, timedelta, timezone
from logging import getLogger
from uuid import UUID, uuid4

from sqlalchemy import func, or_, select, update
from sqlalchemy.dialects.postgresql import insert as pgInsert

from app.interview.interviewTables import (
    diagnosisReports, interviewSessions, interviewTurns, sessionOperations,
)
from app.interview.modelGateway import RawInvoker
from app.interview.reportModels import (
    ReportLockedPreview, ReportPreviewTopic, ReportStatusResponse,
)
from app.interview.reportService import (
    aggregateTopicFindings, buildDeterministicSummary, buildQuestionFindings, computeCoverageStatus,
    generateOrLoadSessionReport, rowToReportView,
)
from app.interview.reportModels import DiagnosisReportView, ReportProjectSnapshot
from app.points.pointModels import ReportUnlockAck
from app.points.pointService import (
    PointError, buildUnlockQuote, ensureUserPointAccountInTx, hashUnlockRequest,
    refundFailedReportDelivery, reportCommandTypes, reportTaskLeaseSeconds,
)
from app.points.pointTables import reportUnlocks

reportWorkerLogger = getLogger("uvicorn.error.reportWorker")
activeReportTasks: set[Task] = set()
inFlightOperationIds: set[UUID] = set()
pendingRefundOperationIds: set[UUID] = set()
pendingRefundErrorCode = "PENDING_REFUND"
maxReportRetryAttempts = 3
defaultRefundRetryDelays: tuple[float, ...] = (0.3, 1.0, 2.0)


def buildPreviewFromSession(sessionRow: dict, *, answeredCount: int, skippedCount: int, totalTurns: int) -> ReportLockedPreview:
    """构造未解锁/生成中/失败态允许公开的受限预览（绝不泄露评级、结论、引证或建议）。"""
    snapshot = sessionRow["snapshot"] or {}
    plan = sessionRow["plan"] or {}
    rawTopics = plan.get("topics") or []
    return ReportLockedPreview(
        projectId=sessionRow["projectId"],
        projectName=str(snapshot.get("projectName") or "当前项目"),
        techStack=str(snapshot.get("techStack") or ""),
        seniorityBand=sessionRow["seniorityBand"],
        answeredCount=answeredCount,
        skippedCount=skippedCount,
        totalTurns=totalTurns,
        topics=[
            ReportPreviewTopic(
                topicId=str(item.get("topicId") or ""),
                criterionName=str(item.get("criterionName") or "前端工程实现"),
                claimText=str(item.get("claimText") or ""),
            )
            for item in rawTopics
        ],
    )


def buildInsufficientCoverageReportView(sessionRow: dict, turns: list[dict]) -> DiagnosisReportView:
    """零有效作答时确定性构造免费覆盖不足视图，不扣积分、不写模型用量。"""
    snapshot = sessionRow["snapshot"] or {}
    plan = sessionRow["plan"] or {}
    topics = list(plan.get("topics") or [])
    projectName = str(snapshot.get("projectName") or "当前项目")
    techStack = str(snapshot.get("techStack") or "")
    findings, stats = aggregateTopicFindings(topics, turns)
    coverageStatus = computeCoverageStatus(findings, stats["answeredCount"])
    summary = buildDeterministicSummary(
        projectName=projectName,
        findings=findings,
        coverageStatus=coverageStatus,
        answeredCount=stats["answeredCount"],
        skippedCount=stats["skippedCount"],
        reportMode="insufficient",
    )
    now = sessionRow["completedAt"] or sessionRow["updatedAt"] or datetime.now(timezone.utc)
    return DiagnosisReportView(
        reportId=sessionRow["sessionId"],
        sessionId=sessionRow["sessionId"],
        projectId=sessionRow["projectId"],
        resumeId=None,
        projectRevision=int(sessionRow["projectRevision"]),
        rubricVersion=str(sessionRow["rubricVersion"]),
        seniorityBand=sessionRow["seniorityBand"],
        reportMode="insufficient",
        coverageStatus="insufficient",
        projectSnapshot=ReportProjectSnapshot(
            projectName=projectName,
            techStack=techStack,
            stopReason=sessionRow["stopReason"],
            answeredCount=stats["answeredCount"],
            skippedCount=stats["skippedCount"],
            totalTurns=stats["totalTurns"],
        ),
        summary=summary,
        findings=findings,
        questionFindings=buildQuestionFindings(topics, turns),
        createdAt=now,
        updatedAt=now,
    )


async def getSessionReportStatus(engine, *, userId: UUID, sessionId: UUID) -> ReportStatusResponse:
    """GET /api/v1/sessions/{sessionId}/report 严格只读实现：不触发模型调用、不扣分、不占名额。"""
    now = datetime.now(timezone.utc)
    async with engine.connect() as connection:
        sessionRow = (await connection.execute(
            select(interviewSessions).where(
                interviewSessions.c.sessionId == sessionId,
                interviewSessions.c.userId == userId,
            )
        )).mappings().one_or_none()
        if sessionRow is None:
            raise PointError(404, "SESSION_NOT_FOUND", "诊断会话不存在。")

        turnRows = (await connection.execute(
            select(interviewTurns)
            .where(interviewTurns.c.sessionId == sessionId)
            .order_by(interviewTurns.c.turnNumber.asc())
        )).mappings().all()
        answeredCount = sum(1 for row in turnRows if row["answerStatus"] == "answered")
        skippedCount = sum(1 for row in turnRows if row["answerStatus"] == "skipped")
        preview = buildPreviewFromSession(
            dict(sessionRow),
            answeredCount=answeredCount,
            skippedCount=skippedCount,
            totalTurns=len(turnRows),
        )

        if sessionRow["status"] != "completed":
            return ReportStatusResponse(sessionId=sessionId, status="notCompleted", preview=preview)

        # 零有效作答按持久化回答判断，直接免费返回 insufficientCoverage。
        if answeredCount == 0:
            existingReport = (await connection.execute(
                select(diagnosisReports).where(
                    diagnosisReports.c.sessionId == sessionId,
                    diagnosisReports.c.userId == userId,
                )
            )).mappings().one_or_none()
            reportView = (
                rowToReportView(
                    dict(existingReport), topics=(sessionRow["plan"] or {}).get("topics"), turns=[dict(r) for r in turnRows],
                )
                if existingReport is not None
                else buildInsufficientCoverageReportView(dict(sessionRow), [dict(r) for r in turnRows])
            )
            return ReportStatusResponse(
                sessionId=sessionId,
                status="insufficientCoverage",
                preview=preview,
                report=reportView,
            )

        unlockRow = (await connection.execute(
            select(reportUnlocks).where(
                reportUnlocks.c.sessionId == sessionId,
                reportUnlocks.c.userId == userId,
            )
        )).mappings().one_or_none()

        reportRow = (await connection.execute(
            select(diagnosisReports).where(
                diagnosisReports.c.sessionId == sessionId,
                diagnosisReports.c.userId == userId,
            )
        )).mappings().one_or_none()

        # 已有未退款权益且报告已落库 → 直接返回可读报告（降级简版升级期间仍可读）。
        if unlockRow is not None and unlockRow["refundedAt"] is None and reportRow is not None:
            return ReportStatusResponse(
                sessionId=sessionId,
                status="ready",
                preview=preview,
                report=rowToReportView(
                    dict(reportRow), topics=(sessionRow["plan"] or {}).get("topics"), turns=[dict(r) for r in turnRows],
                ),
            )

        latestOp = (await connection.execute(
            select(sessionOperations)
            .where(
                sessionOperations.c.sessionId == sessionId,
                sessionOperations.c.userId == userId,
                sessionOperations.c.commandType.in_(reportCommandTypes),
            )
            .order_by(sessionOperations.c.generation.desc(), sessionOperations.c.createdAt.desc())
            .limit(1)
        )).mappings().one_or_none()

        # 已解锁且任务正在生成（含租约有效期内）→ 返回 generating 供前端轮询。
        if unlockRow is not None and unlockRow["refundedAt"] is None:
            if latestOp is not None and latestOp["status"] == "running":
                return ReportStatusResponse(
                    sessionId=sessionId,
                    status="generating",
                    preview=preview,
                    operationId=latestOp["operationId"],
                )
            if unlockRow["entitlementSource"] == "legacyMigration":
                return ReportStatusResponse(
                    sessionId=sessionId,
                    status="legacyReadyToGenerate",
                    preview=preview,
                )
            return ReportStatusResponse(
                sessionId=sessionId,
                status="generating",
                preview=preview,
                operationId=latestOp["operationId"] if latestOp else None,
            )

        # 之前解锁后最终不可交付并已退款 → 返回 deliveryFailed 及退款积分与重新报价。
        quote = await buildUnlockQuote(connection, userId=userId, sessionId=sessionId, now=now)
        if unlockRow is not None and unlockRow["refundedAt"] is not None:
            return ReportStatusResponse(
                sessionId=sessionId,
                status="deliveryFailed",
                preview=preview,
                quote=quote,
                operationId=latestOp["operationId"] if latestOp else None,
                refundedPoints=int(unlockRow["bonusUsed"]) + int(unlockRow["purchasedUsed"]),
            )

        return ReportStatusResponse(
            sessionId=sessionId,
            status="locked",
            preview=preview,
            quote=quote,
        )


async def retryReportOperationInTx(
    engine,
    *,
    userId: UUID,
    sessionId: UUID,
    idempotencyKey: str,
    targetOperationId: UUID | None = None,
) -> tuple[ReportUnlockAck, bool, bool]:
    """为已获权益的会话登记重试或降级简版升级任务；返回 (ack, shouldDispatch, isUpgradeFallback)。"""
    now = datetime.now(timezone.utc)
    requestHash = hashUnlockRequest({
        "action": "reportRetry",
        "sessionId": str(sessionId),
        "operationId": str(targetOperationId) if targetOperationId else None,
    })

    async with engine.begin() as connection:
        # 全局锁序第 1 步：先锁 interviewSessions，确保同会话并发重试与解锁/退分严格串行。
        sessionExists = await connection.scalar(
            select(interviewSessions.c.sessionId)
            .where(
                interviewSessions.c.sessionId == sessionId,
                interviewSessions.c.userId == userId,
            )
            .with_for_update()
        )
        if sessionExists is None:
            raise PointError(404, "SESSION_NOT_FOUND", "诊断会话不存在。")

        existingOp = (await connection.execute(
            select(sessionOperations).where(
                sessionOperations.c.userId == userId,
                sessionOperations.c.sessionId == sessionId,
                sessionOperations.c.idempotencyKey == idempotencyKey,
            )
        )).mappings().one_or_none()
        if existingOp is not None:
            if existingOp["requestHash"] != requestHash:
                raise PointError(409, "IDEMPOTENCY_CONFLICT", "同一幂等键不能提交不同的重试请求。")
            if existingOp["status"] == "failed":
                raise PointError(
                    409,
                    "REPORT_RETRY_FAILED",
                    "原重试请求未能完成报告生成，请发起新的重试请求。",
                    extra={"operationId": str(existingOp["operationId"])},
                )
            account = await ensureUserPointAccountInTx(connection, userId=userId, forUpdate=False)
            unlockRow = (await connection.execute(
                select(reportUnlocks).where(
                    reportUnlocks.c.sessionId == sessionId,
                    reportUnlocks.c.userId == userId,
                    reportUnlocks.c.refundedAt.is_(None),
                )
            )).mappings().one_or_none()
            source = unlockRow["entitlementSource"] if unlockRow else "pointsUnlock"
            paid = int(unlockRow["paidPoints"]) if unlockRow else 0
            return ReportUnlockAck(
                status="generating" if existingOp["status"] == "running" else "ready",
                operationId=existingOp["operationId"],
                entitlementSource=source,
                paidPoints=paid,
                remainingBalance=int(account["bonusBalance"]) + int(account["purchasedBalance"]),
                bonusBalance=int(account["bonusBalance"]),
                purchasedBalance=int(account["purchasedBalance"]),
            ), False, False

        unlockRow = (await connection.execute(
            select(reportUnlocks)
            .where(
                reportUnlocks.c.sessionId == sessionId,
                reportUnlocks.c.userId == userId,
                reportUnlocks.c.refundedAt.is_(None),
            )
            .with_for_update()
        )).mappings().one_or_none()
        if unlockRow is None:
            raise PointError(409, "REPORT_NOT_UNLOCKED", "该报告尚未解锁或已退款，请先解锁后再生成。")

        account = await ensureUserPointAccountInTx(connection, userId=userId, forUpdate=False)
        bonusBalance = int(account["bonusBalance"])
        purchasedBalance = int(account["purchasedBalance"])

        reportRow = (await connection.execute(
            select(diagnosisReports.c.reportMode).where(diagnosisReports.c.sessionId == sessionId)
        )).mappings().one_or_none()
        if reportRow is not None and reportRow["reportMode"] != "fallback":
            return ReportUnlockAck(
                status="ready",
                operationId=None,
                entitlementSource=unlockRow["entitlementSource"],
                paidPoints=int(unlockRow["paidPoints"]),
                remainingBalance=bonusBalance + purchasedBalance,
                bonusBalance=bonusBalance,
                purchasedBalance=purchasedBalance,
            ), False, False

        isUpgradeFallback = reportRow is not None and reportRow["reportMode"] == "fallback"
        # 仅统计当前有效权益生效后的操作次数（扣除首次解锁本身），避免受历史失败退款记录牵连。
        opsSinceUnlock = int(await connection.scalar(
            select(func.count()).select_from(sessionOperations).where(
                sessionOperations.c.sessionId == sessionId,
                sessionOperations.c.commandType.in_(reportCommandTypes),
                sessionOperations.c.createdAt >= unlockRow["unlockedAt"],
            )
        ) or 0)
        retriesUsed = max(0, opsSinceUnlock - 1)
        if retriesUsed >= maxReportRetryAttempts:
            raise PointError(409, "REPORT_RETRY_LIMIT", "该报告已达到最大重试次数，当前简版报告仍可正常查看。")

        activeOp = (await connection.execute(
            select(sessionOperations).where(
                sessionOperations.c.sessionId == sessionId,
                sessionOperations.c.commandType.in_(reportCommandTypes),
                sessionOperations.c.status == "running",
                sessionOperations.c.leaseUntil > now,
            ).limit(1)
        )).mappings().one_or_none()
        if activeOp is not None:
            return ReportUnlockAck(
                status="generating",
                operationId=activeOp["operationId"],
                entitlementSource=unlockRow["entitlementSource"],
                paidPoints=int(unlockRow["paidPoints"]),
                remainingBalance=bonusBalance + purchasedBalance,
                bonusBalance=bonusBalance,
                purchasedBalance=purchasedBalance,
            ), False, isUpgradeFallback

        maxGen = int(await connection.scalar(
            select(func.coalesce(func.max(sessionOperations.c.generation), 0)).where(
                sessionOperations.c.sessionId == sessionId,
                sessionOperations.c.commandType.in_(reportCommandTypes),
            )
        ) or 0)
        opId = uuid4()
        await connection.execute(pgInsert(sessionOperations).values(
            operationId=opId,
            sessionId=sessionId,
            userId=userId,
            idempotencyKey=idempotencyKey,
            commandType="upgradeFallbackReport" if isUpgradeFallback else "generateReport",
            requestHash=requestHash,
            status="running",
            generation=maxGen + 1,
            leaseUntil=now + timedelta(seconds=reportTaskLeaseSeconds),
        ))
        return ReportUnlockAck(
            status="generating",
            operationId=opId,
            entitlementSource=unlockRow["entitlementSource"],
            paidPoints=int(unlockRow["paidPoints"]),
            remainingBalance=bonusBalance + purchasedBalance,
            bonusBalance=bonusBalance,
            purchasedBalance=purchasedBalance,
        ), True, isUpgradeFallback


async def executeReportOperation(
    engine,
    *,
    userId: UUID,
    sessionId: UUID,
    operationId: UUID,
    retryFallback: bool = False,
    rawInvoker: RawInvoker | None = None,
    refundRetryDelays: tuple[float, ...] = defaultRefundRetryDelays,
) -> None:
    """在事务外执行报告汇总并更新操作状态；若出现不可恢复异常则带退避重试自动退分，绝不裸崩卡死任务。"""
    inFlightOperationIds.add(operationId)
    try:
        async with engine.connect() as connection:
            opRow = (await connection.execute(
                select(sessionOperations).where(sessionOperations.c.operationId == operationId)
            )).mappings().one_or_none()
            if opRow is None or opRow["status"] != "running":
                return
            opGeneration = int(opRow["generation"])

        await generateOrLoadSessionReport(
            engine,
            userId=userId,
            sessionId=sessionId,
            retryFallback=retryFallback,
            rawInvoker=rawInvoker,
            requireActiveUnlock=True,
            operationId=operationId,
            opGeneration=opGeneration,
        )

        async with engine.begin() as connection:
            # 兜底幂等标记成功（若报告已存在走早返回路径，仍能收敛操作状态）；仅允许最新代次执行者覆盖。
            await connection.execute(
                update(sessionOperations)
                .where(
                    sessionOperations.c.operationId == operationId,
                    sessionOperations.c.generation == opGeneration,
                    sessionOperations.c.status == "running",
                )
                .values(status="succeeded", leaseUntil=None, updatedAt=func.now())
            )
        pendingRefundOperationIds.discard(operationId)
    except Exception as error:
        reportWorkerLogger.warning(
            "报告生成任务异常 sessionId=%s operationId=%s reason=%s",
            sessionId, operationId, type(error).__name__,
        )
        # 优先持久化待退分标记，确保即使随后进程重启清空内存，恢复器也只走纯退分而不重跑模型。
        try:
            async with engine.begin() as connection:
                await connection.execute(
                    update(sessionOperations)
                    .where(
                        sessionOperations.c.operationId == operationId,
                        sessionOperations.c.status == "running",
                    )
                    .values(errorCode=pendingRefundErrorCode, updatedAt=func.now())
                )
        except Exception:
            pass

        # 若最终没有任何可交付报告，带退避重试执行原路退分；即便数据库短暂不可用也不崩溃，登记待恢复队列由巡检循环兜底。
        delays = (0.0,) + tuple(refundRetryDelays)
        refundHandled = False
        for attempt, delay in enumerate(delays, start=1):
            if delay > 0:
                await sleep(delay)
            try:
                await refundFailedReportDelivery(
                    engine,
                    userId=userId,
                    sessionId=sessionId,
                    operationId=operationId,
                    errorCode="REPORT_DELIVERY_FAILED",
                )
                refundHandled = True
                break
            except Exception as refundError:
                reportWorkerLogger.warning(
                    "报告失败退分重试受阻 attempt=%d/%d sessionId=%s operationId=%s reason=%s",
                    attempt, len(delays), sessionId, operationId, type(refundError).__name__,
                )
        if refundHandled:
            pendingRefundOperationIds.discard(operationId)
        else:
            pendingRefundOperationIds.add(operationId)
    finally:
        inFlightOperationIds.discard(operationId)


def scheduleReportTask(
    engine,
    *,
    userId: UUID,
    sessionId: UUID,
    operationId: UUID,
    retryFallback: bool = False,
) -> Task:
    """在当前 FastAPI 事件循环中异步派发报告生成任务并跟踪句柄，避免任务被 GC 回收。"""
    inFlightOperationIds.add(operationId)
    task = create_task(executeReportOperation(
        engine,
        userId=userId,
        sessionId=sessionId,
        operationId=operationId,
        retryFallback=retryFallback,
    ))
    activeReportTasks.add(task)
    task.add_done_callback(activeReportTasks.discard)
    return task


async def executePendingRefundOperation(
    engine,
    *,
    userId: UUID,
    sessionId: UUID,
    operationId: UUID,
) -> None:
    """对退分重试耗尽的失败任务执行纯退分收敛，不再重复调用模型生成报告。"""
    inFlightOperationIds.add(operationId)
    try:
        await refundFailedReportDelivery(
            engine,
            userId=userId,
            sessionId=sessionId,
            operationId=operationId,
            errorCode="REPORT_DELIVERY_FAILED",
        )
        pendingRefundOperationIds.discard(operationId)
    except Exception as refundError:
        pendingRefundOperationIds.add(operationId)
        reportWorkerLogger.warning(
            "巡检退分收敛受阻 sessionId=%s operationId=%s reason=%s",
            sessionId, operationId, type(refundError).__name__,
        )
    finally:
        inFlightOperationIds.discard(operationId)


def schedulePendingRefundTask(
    engine,
    *,
    userId: UUID,
    sessionId: UUID,
    operationId: UUID,
) -> Task:
    """派发纯退分收敛任务并跟踪句柄，避免退分失败后误入重新生成流程。"""
    inFlightOperationIds.add(operationId)
    task = create_task(executePendingRefundOperation(
        engine,
        userId=userId,
        sessionId=sessionId,
        operationId=operationId,
    ))
    activeReportTasks.add(task)
    task.add_done_callback(activeReportTasks.discard)
    return task


async def recoverPendingReportTasks(engine, *, includeFresh: bool = True) -> int:
    """扫描未完成的持久化报告任务并用数据库原子抢占租约：待退分任务直走退分，其余保留原升级意图恢复执行。"""
    now = datetime.now(timezone.utc)
    newLeaseUntil = now + timedelta(seconds=reportTaskLeaseSeconds)
    claimedRows: list[dict] = []
    try:
        query = select(
            sessionOperations.c.operationId,
            sessionOperations.c.sessionId,
            sessionOperations.c.userId,
            sessionOperations.c.commandType,
            sessionOperations.c.errorCode,
        ).where(
            sessionOperations.c.commandType.in_(reportCommandTypes),
            sessionOperations.c.status == "running",
        )
        if not includeFresh:
            conditions = [
                sessionOperations.c.leaseUntil.is_(None),
                sessionOperations.c.leaseUntil <= now,
                sessionOperations.c.errorCode == pendingRefundErrorCode,
            ]
            if pendingRefundOperationIds:
                conditions.append(sessionOperations.c.operationId.in_(list(pendingRefundOperationIds)))
            query = query.where(or_(*conditions))
        query = query.with_for_update(skip_locked=True)

        async with engine.begin() as connection:
            rows = (await connection.execute(query)).mappings().all()
            claimIds: list[UUID] = []
            for row in rows:
                opId = row["operationId"]
                if opId in inFlightOperationIds:
                    continue
                claimIds.append(opId)
                claimedRows.append(dict(row))
            if claimIds:
                # 原子续期租约后再派发，确保其他 Worker 不会重复接管同一任务。
                await connection.execute(
                    update(sessionOperations)
                    .where(sessionOperations.c.operationId.in_(claimIds))
                    .values(leaseUntil=newLeaseUntil, updatedAt=func.now())
                )
    except Exception as error:
        reportWorkerLogger.warning("恢复报告任务扫描跳过 reason=%s", type(error).__name__)
        return 0

    dispatched = 0
    for row in claimedRows:
        opId = row["operationId"]
        if opId in pendingRefundOperationIds or row.get("errorCode") == pendingRefundErrorCode:
            # 内存或持久化标记为待退分的任务直接走纯退分收敛，即使服务重启也不消耗模型重新生成。
            schedulePendingRefundTask(
                engine,
                userId=row["userId"],
                sessionId=row["sessionId"],
                operationId=opId,
            )
        else:
            scheduleReportTask(
                engine,
                userId=row["userId"],
                sessionId=row["sessionId"],
                operationId=opId,
                retryFallback=(row["commandType"] == "upgradeFallbackReport"),
            )
        dispatched += 1
    if dispatched:
        reportWorkerLogger.info("已恢复 %d 个未完成的报告生成任务。", dispatched)
    return dispatched


def startReportRecoveryLoop(engine, *, intervalSeconds: float = 15.0) -> Task:
    """启动轻量后台巡检循环，定期恢复因数据库短暂抖动或租约过期而滞留的报告任务，并自动补记解析 Token 账本。"""
    from app.projects.projectParser import flushPendingUsageBacklog

    async def loop():
        try:
            while True:
                await sleep(intervalSeconds)
                await recoverPendingReportTasks(engine, includeFresh=False)
                await flushPendingUsageBacklog(engine)
        except CancelledError:
            return

    task = create_task(loop())
    activeReportTasks.add(task)
    task.add_done_callback(activeReportTasks.discard)
    return task
