"""诊断会话三段式协调服务：短事务抢租约、事务外跑图、短事务投影与 Token 记账。"""

from dataclasses import asdict
from datetime import datetime, timedelta, timezone
from hashlib import sha256
from json import dumps
from logging import getLogger
from uuid import UUID, uuid4

from langgraph.types import Command
from sqlalchemy import delete, func, insert, select, update

from app.interview.diagnosisGraph import defaultLimits, graphVersion
from app.interview.frontendRubric import SeniorityBand, rubricVersion
from app.interview.interviewTables import (
    diagnosisReports, interviewSessions, interviewTurns, sessionOperations,
)
from app.interview.modelGateway import GatewayError, langsmithTracingContext
from app.interview.sessionModels import (
    PendingQuestionView, SessionActionInput, SessionCreateInput, SessionListItem,
    SessionRewindInput, SessionTopicSummary, SessionTurnItem, SessionView,
)
from app.interview.usageTracker import (
    logDailyUsage, logSessionUsage, recordUsageEvents, summarizeDailyUsage, summarizeSessionUsage,
)
from app.projects.claimExtractor import (
    ClaimProjectNotFound, extractAndStoreProjectClaims, fetchProjectAndClaims,
)
from app.projects.projectParser import ProjectModelError
from app.projects.projectTables import projects

sessionLogger = getLogger("uvicorn.error.interviewSession")
leaseSeconds = 200


class SessionError(Exception):
    """诊断会话领域异常，映射为固定公开状态码与错误码。"""

    def __init__(self, statusCode: int, code: str, message: str):
        super().__init__(message)
        self.statusCode = statusCode
        self.code = code
        self.message = message


def hashPayload(data: dict) -> str:
    """计算规范化请求指纹，用于识别同幂等键不同负载冲突。"""
    return sha256(dumps(data, sort_keys=True, ensure_ascii=False).encode("utf-8")).hexdigest()


def buildSessionView(
    sessionRow: dict,
    *,
    pendingQuestion: dict | None,
    topicSummaryNote: str | None = None,
    draftAnswerText: str | None = None,
) -> SessionView:
    """将业务表记录与当前待答题组装为公开会话视图（不包含 Token 统计）。"""
    snapshot = sessionRow["snapshot"] or {}
    plan = sessionRow["plan"] or {}
    topicsRaw = plan.get("topics") or []
    limits = plan.get("limits") or defaultLimits
    return SessionView(
        sessionId=sessionRow["sessionId"],
        projectId=sessionRow["projectId"],
        projectName=str(snapshot.get("projectName") or ""),
        projectRevision=int(sessionRow["projectRevision"]),
        seniorityBand=sessionRow["seniorityBand"],
        status=sessionRow["status"],
        version=int(sessionRow["version"]),
        currentTurnNumber=int(sessionRow["currentTurnNumber"]),
        maxQuestions=int(limits.get("maxQuestions", defaultLimits["maxQuestions"])),
        stopReason=sessionRow["stopReason"],
        topicSummaryNote=topicSummaryNote,
        topics=[
            SessionTopicSummary(
                topicId=item["topicId"],
                criterionId=item["criterionId"],
                criterionName=item["criterionName"],
                claimText=item["claimText"],
                status=item.get("status", "open"),
                depth=int(item.get("depth", 0)),
                coveredAngles=list(item.get("coveredAngles") or []),
                openGaps=list(item.get("openGaps") or []),
            )
            for item in topicsRaw
        ],
        pendingQuestion=PendingQuestionView.model_validate(pendingQuestion) if pendingQuestion else None,
        draftAnswerText=draftAnswerText,
        createdAt=sessionRow["createdAt"],
        updatedAt=sessionRow["updatedAt"],
        completedAt=sessionRow["completedAt"],
    )


async def loadPendingQuestionFromTurns(connection, sessionId: UUID, currentQuestionId: UUID | None) -> dict | None:
    """仅从业务表读取当前待答题，供刷新恢复使用而不触碰图状态。"""
    if currentQuestionId is None:
        return None
    row = (await connection.execute(
        select(
            interviewTurns.c.questionId,
            interviewTurns.c.turnNumber,
            interviewTurns.c.topicId,
            interviewTurns.c.criterionId,
            interviewTurns.c.questionIntent,
            interviewTurns.c.questionText,
        ).where(
            interviewTurns.c.sessionId == sessionId,
            interviewTurns.c.questionId == currentQuestionId,
            interviewTurns.c.answerStatus == "pending",
        )
    )).mappings().one_or_none()
    if row is None:
        return None
    return {
        "questionId": row["questionId"],
        "turnNumber": row["turnNumber"],
        "topicId": row["topicId"],
        "topicName": row["criterionId"],
        "criterionId": row["criterionId"],
        "intent": row["questionIntent"],
        "targetAngle": row["questionIntent"],
        "effectiveBand": "mid_2_5",
        "text": row["questionText"],
    }


async def loadSessionView(engine, *, userId: UUID, sessionId: UUID, topicSummaryNote: str | None = None) -> SessionView:
    """只读读取本人会话视图及最新 Token 消耗汇总。"""
    async with engine.connect() as connection:
        row = (await connection.execute(
            select(interviewSessions).where(
                interviewSessions.c.sessionId == sessionId,
                interviewSessions.c.userId == userId,
            )
        )).mappings().one_or_none()
        if row is None:
            raise SessionError(404, "SESSION_NOT_FOUND", "诊断会话不存在。")
        sessionDict = dict(row)
        pending = None
        if sessionDict["status"] == "awaitingAnswer":
            pending = (sessionDict["plan"] or {}).get("pendingQuestion") or await loadPendingQuestionFromTurns(
                connection, sessionId, sessionDict["currentQuestionId"],
            )
    return buildSessionView(sessionDict, pendingQuestion=pending, topicSummaryNote=topicSummaryNote)


async def listUserSessions(
    engine,
    *,
    userId: UUID,
    projectId: UUID | None = None,
    resumeId: UUID | None = None,
) -> list[SessionListItem]:
    """按更新时间倒序返回当前用户的历史诊断会话摘要，支持按项目或简历过滤并附带有效作答数与报告就绪态。"""
    answeredSubquery = (
        select(
            interviewTurns.c.sessionId.label("sessionId"),
            func.count(interviewTurns.c.turnId).label("answeredTurnCount"),
        )
        .where(interviewTurns.c.answerStatus == "answered")
        .group_by(interviewTurns.c.sessionId)
        .subquery()
    )
    query = (
        select(
            interviewSessions,
            diagnosisReports.c.reportId.label("reportId"),
            diagnosisReports.c.reportMode.label("reportMode"),
            func.coalesce(answeredSubquery.c.answeredTurnCount, 0).label("answeredTurnCount"),
        )
        .select_from(
            interviewSessions.outerjoin(
                diagnosisReports,
                diagnosisReports.c.sessionId == interviewSessions.c.sessionId,
            ).outerjoin(
                answeredSubquery,
                answeredSubquery.c.sessionId == interviewSessions.c.sessionId,
            )
        )
        .where(
            interviewSessions.c.userId == userId,
            interviewSessions.c.status != "abandoned",
        )
    )
    if projectId is not None:
        query = query.where(interviewSessions.c.projectId == projectId)
    if resumeId is not None:
        query = query.where(
            interviewSessions.c.projectId.in_(
                select(projects.c.projectId).where(
                    projects.c.userId == userId,
                    projects.c.resumeId == resumeId,
                )
            )
        )
    query = query.order_by(interviewSessions.c.updatedAt.desc(), interviewSessions.c.sessionId.desc()).limit(50)
    async with engine.connect() as connection:
        rows = (await connection.execute(query)).mappings().all()
    return [
        SessionListItem(
            sessionId=row["sessionId"],
            projectId=row["projectId"],
            projectName=str((row["snapshot"] or {}).get("projectName") or ""),
            seniorityBand=row["seniorityBand"],
            status=row["status"],
            currentTurnNumber=int(row["currentTurnNumber"]),
            stopReason=row["stopReason"],
            answeredTurnCount=int(row.get("answeredTurnCount") or 0),
            hasReport=row.get("reportId") is not None,
            reportMode=row.get("reportMode"),
            createdAt=row["createdAt"],
            updatedAt=row["updatedAt"],
            completedAt=row["completedAt"],
        )
        for row in rows
    ]


async def listSessionTurns(engine, *, userId: UUID, sessionId: UUID) -> list[SessionTurnItem]:
    """校验归属后按题序返回全部可见问答记录。"""
    async with engine.connect() as connection:
        exists = await connection.scalar(
            select(interviewSessions.c.sessionId).where(
                interviewSessions.c.sessionId == sessionId,
                interviewSessions.c.userId == userId,
            )
        )
        if exists is None:
            raise SessionError(404, "SESSION_NOT_FOUND", "诊断会话不存在。")
        rows = (await connection.execute(
            select(interviewTurns)
            .where(interviewTurns.c.sessionId == sessionId)
            .order_by(interviewTurns.c.turnNumber.asc())
        )).mappings().all()
    return [SessionTurnItem.model_validate(dict(row)) for row in rows]


async def startOrResumeSession(
    engine,
    graph,
    *,
    userId: UUID,
    payload: SessionCreateInput,
) -> SessionView:
    """发起项目深度诊断；若存在进行中会话且非强制新建则自动恢复，否则按需补提声明并生成首题。"""
    requestFingerprint = hashPayload({
        "projectId": str(payload.projectId),
        "seniorityBand": payload.seniorityBand,
        "forceNew": payload.forceNew,
    })
    now = datetime.now(timezone.utc)

    async with engine.connect() as connection:
        projectRow = (await connection.execute(
            select(
                projects.c.projectId, projects.c.userId, projects.c.resumeId,
                projects.c.projectName, projects.c.projectDescription, projects.c.techStack,
                projects.c.workContent, projects.c.workResults, projects.c.revision,
            ).where(projects.c.projectId == payload.projectId, projects.c.userId == userId)
        )).mappings().one_or_none()
        if projectRow is None:
            raise SessionError(404, "PROJECT_NOT_FOUND", "项目不存在。")

        # 先行快速幂等检查：若相同幂等键已建单成功，直接复用原会话，避免多余的声明提取调用。
        preExistingStart = (await connection.execute(
            select(sessionOperations)
            .where(
                sessionOperations.c.userId == userId,
                sessionOperations.c.commandType == "start",
                sessionOperations.c.idempotencyKey == payload.idempotencyKey,
            )
            .order_by(sessionOperations.c.createdAt.desc())
            .limit(1)
        )).mappings().one_or_none()
        if preExistingStart is not None:
            if preExistingStart["requestHash"] != requestFingerprint:
                raise SessionError(409, "IDEMPOTENCY_CONFLICT", "同一幂等键不能提交不同的诊断启动请求。")
            if preExistingStart["status"] == "succeeded":
                return await loadSessionView(engine, userId=userId, sessionId=preExistingStart["sessionId"])
            if preExistingStart["status"] == "running" and (
                preExistingStart["leaseUntil"] is None or preExistingStart["leaseUntil"] > now
            ):
                raise SessionError(409, "OPERATION_IN_PROGRESS", "正在为你准备首道诊断问题，请稍候。")

        if not payload.forceNew:
            existingId = await connection.scalar(
                select(interviewSessions.c.sessionId)
                .where(
                    interviewSessions.c.userId == userId,
                    interviewSessions.c.projectId == payload.projectId,
                    interviewSessions.c.status == "awaitingAnswer",
                )
                .order_by(interviewSessions.c.updatedAt.desc())
                .limit(1)
            )
            if existingId is not None:
                return await loadSessionView(engine, userId=userId, sessionId=existingId)

    # 检查当前修订下的技术声明；若后台预提取尚未完成，则按需兜底补提。
    try:
        _, claimRows = await fetchProjectAndClaims(engine, userId=userId, projectId=payload.projectId)
    except ClaimProjectNotFound:
        raise SessionError(404, "PROJECT_NOT_FOUND", "项目不存在。") from None

    if not claimRows:
        try:
            _, claimRows = await extractAndStoreProjectClaims(
                engine, userId=userId, projectId=payload.projectId, expectedRevision=int(projectRow["revision"]),
            )
        except ProjectModelError:
            # 模型暂不可用时仍允许基于通用工程标准开启诊断，避免完全阻塞。
            claimRows = []

    sessionId = uuid4()
    operationId = uuid4()
    threadId = f"diag-{sessionId}"
    resumeId = projectRow["resumeId"]
    projectSummary = {
        "projectName": projectRow["projectName"],
        "projectDescription": projectRow["projectDescription"],
        "techStack": projectRow["techStack"] or "",
        "workContent": projectRow["workContent"],
        "workResults": projectRow["workResults"],
    }
    serializedClaims = [
        {
            "claimId": str(item["claimId"]),
            "claimText": item["claimText"],
            "sourceType": item["sourceType"],
            "sourceField": item["sourceField"],
            "evidenceQuote": item["evidenceQuote"],
            "knowledgePoints": list(item["knowledgePoints"] or []),
            "status": item["status"],
        }
        for item in claimRows
    ]
    snapshot = {
        "projectName": projectRow["projectName"],
        "projectSummary": projectSummary,
        "claims": serializedClaims,
        "resumeId": str(resumeId) if resumeId is not None else None,
    }

    # 阶段 A：锁项目行串行化建会话，先按 (userId, start, idempotencyKey) 与进行中/准备中会话查重，防止并发重复建单。
    reuseSessionId: UUID | None = None
    now = datetime.now(timezone.utc)
    async with engine.begin() as connection:
        lockedProjectId = await connection.scalar(
            select(projects.c.projectId)
            .where(projects.c.projectId == payload.projectId, projects.c.userId == userId)
            .with_for_update()
        )
        if lockedProjectId is None:
            raise SessionError(404, "PROJECT_NOT_FOUND", "项目不存在。")

        existingStart = (await connection.execute(
            select(sessionOperations)
            .where(
                sessionOperations.c.userId == userId,
                sessionOperations.c.commandType == "start",
                sessionOperations.c.idempotencyKey == payload.idempotencyKey,
            )
            .order_by(sessionOperations.c.createdAt.desc())
            .limit(1)
        )).mappings().one_or_none()
        if existingStart is not None:
            if existingStart["requestHash"] != requestFingerprint:
                raise SessionError(409, "IDEMPOTENCY_CONFLICT", "同一幂等键不能提交不同的诊断启动请求。")
            if existingStart["status"] == "succeeded":
                reuseSessionId = existingStart["sessionId"]
            elif existingStart["status"] == "running" and (
                existingStart["leaseUntil"] is None or existingStart["leaseUntil"] > now
            ):
                raise SessionError(409, "OPERATION_IN_PROGRESS", "正在为你准备首道诊断问题，请稍候。")
            elif existingStart["status"] == "failed":
                raise SessionError(409, "SESSION_START_FAILED", "原诊断启动请求已失败，请发起新请求重试。")

        if reuseSessionId is None and not payload.forceNew:
            activeSession = (await connection.execute(
                select(interviewSessions.c.sessionId, interviewSessions.c.status)
                .where(
                    interviewSessions.c.userId == userId,
                    interviewSessions.c.projectId == payload.projectId,
                    interviewSessions.c.status.in_(("awaitingAnswer", "preparing")),
                )
                .order_by(interviewSessions.c.updatedAt.desc())
                .limit(1)
            )).mappings().one_or_none()
            if activeSession is not None:
                if activeSession["status"] == "awaitingAnswer":
                    reuseSessionId = activeSession["sessionId"]
                else:
                    # 仅当 preparing 会话的启动操作仍在租约有效期内才拦截，过期孤儿会话允许新建。
                    activeStartOp = await connection.scalar(
                        select(sessionOperations.c.operationId).where(
                            sessionOperations.c.sessionId == activeSession["sessionId"],
                            sessionOperations.c.commandType == "start",
                            sessionOperations.c.status == "running",
                            sessionOperations.c.leaseUntil > now,
                        ).limit(1)
                    )
                    if activeStartOp is not None:
                        raise SessionError(409, "OPERATION_IN_PROGRESS", "该项目已有正在初始化的诊断会话，请稍候。")

        if reuseSessionId is None:
            await connection.execute(insert(interviewSessions).values(
                sessionId=sessionId,
                userId=userId,
                projectId=payload.projectId,
                projectRevision=int(projectRow["revision"]),
                role="frontend",
                seniorityBand=payload.seniorityBand,
                threadId=threadId,
                snapshot=snapshot,
                plan={"limits": defaultLimits, "topics": []},
                status="preparing",
                currentTurnNumber=0,
                version=1,
                graphVersion=graphVersion,
                rubricVersion=rubricVersion,
            ))
            await connection.execute(insert(sessionOperations).values(
                operationId=operationId,
                sessionId=sessionId,
                userId=userId,
                idempotencyKey=payload.idempotencyKey,
                commandType="start",
                requestHash=requestFingerprint,
                status="running",
                generation=1,
                leaseUntil=now + timedelta(seconds=leaseSeconds),
            ))
    if reuseSessionId is not None:
        return await loadSessionView(engine, userId=userId, sessionId=reuseSessionId)

    # 阶段 B：事务外运行 LangGraph 生成计划与首题并在 waitForAction 中断。
    config = {"configurable": {"thread_id": threadId}}
    initialState = {
        "sessionId": str(sessionId),
        "seniorityBand": payload.seniorityBand,
        "projectSummary": projectSummary,
        "claims": serializedClaims,
        "limits": defaultLimits,
    }
    try:
        with langsmithTracingContext():
            await graph.ainvoke(initialState, config)
        graphSnap = await graph.aget_state(config)
        values = graphSnap.values
        pendingQuestion = values["pendingQuestion"]
        usageEvents = list(values.get("lastUsageEvents") or [])
    except Exception as error:
        failedUsage = [asdict(item) for item in error.usageEvents] if isinstance(error, GatewayError) and error.usageEvents else []
        async with engine.begin() as connection:
            await connection.execute(
                update(interviewSessions)
                .where(interviewSessions.c.sessionId == sessionId)
                .values(status="failed", updatedAt=func.now())
            )
            await connection.execute(
                update(sessionOperations)
                .where(sessionOperations.c.operationId == operationId)
                .values(status="failed", errorCode="SESSION_START_FAILED", leaseUntil=None, updatedAt=func.now())
            )
            if failedUsage:
                await recordUsageEvents(
                    connection,
                    userId=userId,
                    events=failedUsage,
                    operationId=operationId,
                    sessionId=sessionId,
                    resumeId=resumeId,
                    projectId=payload.projectId,
                )
        raise SessionError(503, "SESSION_START_FAILED", "暂时无法启动诊断会话，请稍后重试。") from None

    # 阶段 C：短事务投影首题、更新会话状态并落账 Token。
    planData = {
        "limits": values.get("limits") or defaultLimits,
        "topics": values.get("topics") or [],
        "pendingQuestion": pendingQuestion,
    }
    async with engine.begin() as connection:
        await connection.execute(insert(interviewTurns).values(
            turnId=uuid4(),
            sessionId=sessionId,
            turnNumber=int(pendingQuestion["turnNumber"]),
            questionId=UUID(pendingQuestion["questionId"]),
            topicId=pendingQuestion["topicId"],
            claimId=UUID(pendingQuestion["claimId"]) if pendingQuestion.get("claimId") else None,
            criterionId=pendingQuestion["criterionId"],
            questionIntent=pendingQuestion["intent"],
            questionText=pendingQuestion["text"],
            answerStatus="pending",
        ))
        if payload.forceNew:
            # 强制新开会话成功落地后，将同项目先前未完成的进行中会话标为 abandoned，避免列表误挂僵尸「继续诊断」。
            await connection.execute(
                update(interviewSessions)
                .where(
                    interviewSessions.c.userId == userId,
                    interviewSessions.c.projectId == payload.projectId,
                    interviewSessions.c.sessionId != sessionId,
                    interviewSessions.c.status == "awaitingAnswer",
                )
                .values(status="abandoned", updatedAt=func.now())
            )
        await connection.execute(
            update(interviewSessions)
            .where(interviewSessions.c.sessionId == sessionId)
            .values(
                plan=planData,
                status="awaitingAnswer",
                currentQuestionId=UUID(pendingQuestion["questionId"]),
                currentTurnNumber=int(pendingQuestion["turnNumber"]),
                version=2,
                updatedAt=func.now(),
            )
        )
        await recordUsageEvents(
            connection,
            userId=userId,
            events=usageEvents,
            operationId=operationId,
            sessionId=sessionId,
            resumeId=resumeId,
            projectId=payload.projectId,
        )
        await connection.execute(
            update(sessionOperations)
            .where(sessionOperations.c.operationId == operationId)
            .values(
                status="succeeded",
                resultTurnNumber=int(pendingQuestion["turnNumber"]),
                leaseUntil=None,
                updatedAt=func.now(),
            )
        )
        sessionUsage = await summarizeSessionUsage(connection, sessionId=sessionId, userId=userId)

    logSessionUsage(
        sessionId=sessionId,
        userId=userId,
        resumeId=resumeId,
        projectId=payload.projectId,
        status="awaitingAnswer",
        summary=sessionUsage,
    )
    return await loadSessionView(engine, userId=userId, sessionId=sessionId)


async def submitSessionAction(
    engine,
    graph,
    *,
    userId: UUID,
    sessionId: UUID,
    payload: SessionActionInput,
) -> SessionView:
    """三段式提交回答/跳过/提前结束：幂等与乐观锁校验 → 唤醒图 → 投影业务表与 Token 记账。"""
    requestFingerprint = hashPayload(payload.model_dump(mode="json"))
    now = datetime.now(timezone.utc)
    operationId = uuid4()

    # 阶段 A：短事务先锁会话，再校验归属、幂等键、并发租约（含过期中断接管）、乐观锁与题号。
    reconcileExistingOp = False
    shouldReturnExisting = False
    async with engine.begin() as connection:
        sessionRow = (await connection.execute(
            select(interviewSessions)
            .where(interviewSessions.c.sessionId == sessionId, interviewSessions.c.userId == userId)
            .with_for_update()
        )).mappings().one_or_none()
        if sessionRow is None:
            raise SessionError(404, "SESSION_NOT_FOUND", "诊断会话不存在。")

        existingOp = (await connection.execute(
            select(sessionOperations).where(
                sessionOperations.c.userId == userId,
                sessionOperations.c.sessionId == sessionId,
                sessionOperations.c.idempotencyKey == payload.idempotencyKey,
            )
        )).mappings().one_or_none()
        if existingOp is not None:
            if existingOp["requestHash"] != requestFingerprint:
                raise SessionError(409, "IDEMPOTENCY_CONFLICT", "同一幂等键不能提交不同的请求内容。")
            if existingOp["status"] == "succeeded":
                shouldReturnExisting = True
            elif existingOp["status"] == "failed":
                raise SessionError(409, "ACTION_FAILED", "原提交未能完成，请刷新后发起新的提交。")
            elif existingOp["status"] == "running":
                if existingOp["leaseUntil"] is not None and existingOp["leaseUntil"] > now:
                    raise SessionError(409, "OPERATION_IN_PROGRESS", "当前题目正在处理中，请稍候。")
                # 原操作租约已过期（进程异常中断）：续租并进入检查点对账，避免同幂等键永久卡在「处理中」。
                reconcileExistingOp = True
                operationId = existingOp["operationId"]
                generation = int(existingOp["generation"])
                await connection.execute(
                    update(sessionOperations)
                    .where(sessionOperations.c.operationId == operationId)
                    .values(leaseUntil=now + timedelta(seconds=leaseSeconds), updatedAt=func.now())
                )

        if not shouldReturnExisting:
            if sessionRow["status"] != "awaitingAnswer":
                raise SessionError(409, "SESSION_NOT_AWAITING", "当前会话不处于待答题状态。")
            if int(sessionRow["version"]) != payload.expectedVersion:
                raise SessionError(409, "SESSION_VERSION_CONFLICT", "会话状态已更新，请刷新后再试。")
            if payload.action in {"answer", "skip"} and sessionRow["currentQuestionId"] != payload.questionId:
                raise SessionError(409, "STALE_QUESTION", "该题目已提交或已切换，请以当前待答题为准。")

            if not reconcileExistingOp:
                runningOp = await connection.scalar(
                    select(sessionOperations.c.operationId).where(
                        sessionOperations.c.sessionId == sessionId,
                        sessionOperations.c.status == "running",
                        sessionOperations.c.leaseUntil > now,
                    ).limit(1)
                )
                if runningOp is not None:
                    raise SessionError(409, "OPERATION_IN_PROGRESS", "当前会话已有正在推进的操作，请稍候。")

                generation = int(sessionRow["version"]) + 1
                await connection.execute(insert(sessionOperations).values(
                    operationId=operationId,
                    sessionId=sessionId,
                    userId=userId,
                    idempotencyKey=payload.idempotencyKey,
                    commandType=payload.action,
                    requestHash=requestFingerprint,
                    status="running",
                    generation=generation,
                    leaseUntil=now + timedelta(seconds=leaseSeconds),
                ))
            threadId = sessionRow["threadId"]
            currentQuestionId = sessionRow["currentQuestionId"]
            projectId = sessionRow["projectId"]
            rawResumeId = (sessionRow["snapshot"] or {}).get("resumeId")
            resumeId = UUID(rawResumeId) if rawResumeId else None

    if shouldReturnExisting:
        return await loadSessionView(engine, userId=userId, sessionId=sessionId)

    # 阶段 B：事务外唤醒 LangGraph 执行评判与路由（中断接管时先对账检查点，已推进则直接补齐业务库投影）。
    config = {"configurable": {"thread_id": threadId}}
    resumeCommand: dict = {"type": payload.action}
    if payload.action == "answer":
        resumeCommand["answerText"] = payload.answerText
    try:
        graphSnap = None
        if reconcileExistingOp:
            existingSnap = await graph.aget_state(config)
            existingValues = existingSnap.values or {}
            existingNextPending = None if len(existingSnap.next) == 0 else existingValues.get("pendingQuestion")
            graphAlreadyAdvanced = (
                len(existingSnap.next) == 0
                or (
                    currentQuestionId is not None
                    and existingNextPending is not None
                    and str(existingNextPending.get("questionId") or "") != str(currentQuestionId)
                )
            )
            if graphAlreadyAdvanced:
                graphSnap = existingSnap

        if graphSnap is None:
            with langsmithTracingContext():
                await graph.ainvoke(Command(resume=resumeCommand), config)
            graphSnap = await graph.aget_state(config)

        values = graphSnap.values
        isCompleted = len(graphSnap.next) == 0
        nextPending = None if isCompleted else values.get("pendingQuestion")
        evaluation = values.get("lastEvaluation")
        usageEvents = list(values.get("lastUsageEvents") or [])
        topicSummaryNote = values.get("topicSummaryNote")
    except Exception as error:
        failedUsage = [asdict(item) for item in error.usageEvents] if isinstance(error, GatewayError) and error.usageEvents else []
        async with engine.begin() as connection:
            await connection.execute(
                update(sessionOperations)
                .where(sessionOperations.c.operationId == operationId)
                .values(status="failed", errorCode="ACTION_FAILED", leaseUntil=None, updatedAt=func.now())
            )
            if failedUsage:
                await recordUsageEvents(
                    connection,
                    userId=userId,
                    events=failedUsage,
                    operationId=operationId,
                    sessionId=sessionId,
                    resumeId=resumeId,
                    projectId=projectId,
                )
        raise SessionError(503, "ACTION_FAILED", "处理回答时遇到异常，你的内容未丢失，请稍后重试。") from None

    # 阶段 C：短事务投影本轮结果、新待答题与 Token 账本。
    answerStatus = "answered" if payload.action == "answer" else ("skipped" if payload.action == "skip" else "cancelled")
    nextStatus = "completed" if isCompleted else "awaitingAnswer"
    planData = {
        "limits": values.get("limits") or defaultLimits,
        "topics": values.get("topics") or [],
        "pendingQuestion": nextPending,
    }
    async with engine.begin() as connection:
        if currentQuestionId is not None:
            await connection.execute(
                update(interviewTurns)
                .where(
                    interviewTurns.c.sessionId == sessionId,
                    interviewTurns.c.questionId == currentQuestionId,
                    interviewTurns.c.answerStatus == "pending",
                )
                .values(
                    answerStatus=answerStatus,
                    answerText=payload.answerText if payload.action == "answer" else None,
                    evaluation=evaluation,
                    answeredAt=func.now(),
                )
            )
        if nextPending is not None:
            await connection.execute(insert(interviewTurns).values(
                turnId=uuid4(),
                sessionId=sessionId,
                turnNumber=int(nextPending["turnNumber"]),
                questionId=UUID(nextPending["questionId"]),
                topicId=nextPending["topicId"],
                claimId=UUID(nextPending["claimId"]) if nextPending.get("claimId") else None,
                criterionId=nextPending["criterionId"],
                questionIntent=nextPending["intent"],
                questionText=nextPending["text"],
                answerStatus="pending",
            ))
        sessionUpdates = {
            "plan": planData,
            "status": nextStatus,
            "currentQuestionId": UUID(nextPending["questionId"]) if nextPending else None,
            "currentTurnNumber": int(nextPending["turnNumber"]) if nextPending else int(values.get("turnNumber") or 0),
            "version": generation,
            "stopReason": values.get("stopReason") if isCompleted else None,
            "updatedAt": func.now(),
        }
        if isCompleted:
            sessionUpdates["completedAt"] = func.now()
        await connection.execute(
            update(interviewSessions)
            .where(interviewSessions.c.sessionId == sessionId, interviewSessions.c.version == payload.expectedVersion)
            .values(**sessionUpdates)
        )
        await recordUsageEvents(
            connection,
            userId=userId,
            events=usageEvents,
            operationId=operationId,
            sessionId=sessionId,
            resumeId=resumeId,
            projectId=projectId,
        )
        await connection.execute(
            update(sessionOperations)
            .where(sessionOperations.c.operationId == operationId)
            .values(
                status="succeeded",
                resultTurnNumber=sessionUpdates["currentTurnNumber"],
                leaseUntil=None,
                updatedAt=func.now(),
            )
        )
        sessionUsage = await summarizeSessionUsage(connection, sessionId=sessionId, userId=userId)

    logSessionUsage(
        sessionId=sessionId,
        userId=userId,
        resumeId=resumeId,
        projectId=projectId,
        status=nextStatus,
        summary=sessionUsage,
    )
    if isCompleted:
        dailySummary = await summarizeDailyUsage(engine)
        logDailyUsage(dailySummary)
    return await loadSessionView(engine, userId=userId, sessionId=sessionId, topicSummaryNote=topicSummaryNote)


async def rewindPreviousTurn(
    engine,
    graph,
    *,
    userId: UUID,
    sessionId: UUID,
    payload: SessionRewindInput,
) -> SessionView:
    """返回上一题重新编辑：利用 LangGraph 原生检查点分叉回溯并保留累计模型调用预算。"""
    if graph is None:
        raise SessionError(503, "GRAPH_UNAVAILABLE", "诊断服务尚未就绪，请稍后重试。")

    now = datetime.now(timezone.utc)
    operationId = uuid4()
    requestFingerprint = hashPayload({
        "action": "rewind",
        "expectedVersion": payload.expectedVersion,
    })

    # 阶段 A：短事务校验幂等、乐观锁与上一题存在性，并抢占操作租约。
    async with engine.begin() as connection:
        existingOp = (await connection.execute(
            select(sessionOperations).where(
                sessionOperations.c.userId == userId,
                sessionOperations.c.sessionId == sessionId,
                sessionOperations.c.idempotencyKey == payload.idempotencyKey,
            )
        )).mappings().one_or_none()
        if existingOp is not None:
            if existingOp["requestHash"] != requestFingerprint:
                raise SessionError(409, "IDEMPOTENCY_CONFLICT", "同一幂等键不能提交不同的请求内容。")
            if existingOp["status"] == "succeeded":
                return await loadSessionView(engine, userId=userId, sessionId=sessionId)
            if existingOp["status"] == "running":
                raise SessionError(409, "OPERATION_IN_PROGRESS", "当前操作正在处理中，请稍候。")

        sessionRow = (await connection.execute(
            select(interviewSessions)
            .where(interviewSessions.c.sessionId == sessionId, interviewSessions.c.userId == userId)
            .with_for_update()
        )).mappings().one_or_none()
        if sessionRow is None:
            raise SessionError(404, "SESSION_NOT_FOUND", "诊断会话不存在。")
        if sessionRow["status"] != "awaitingAnswer":
            raise SessionError(409, "SESSION_NOT_AWAITING", "仅进行中的诊断支持返回上一题修改。")
        if int(sessionRow["version"]) != payload.expectedVersion:
            raise SessionError(409, "SESSION_VERSION_CONFLICT", "会话状态已更新，请刷新后再试。")

        runningOp = await connection.scalar(
            select(sessionOperations.c.operationId).where(
                sessionOperations.c.sessionId == sessionId,
                sessionOperations.c.status == "running",
                sessionOperations.c.leaseUntil > now,
            ).limit(1)
        )
        if runningOp is not None:
            raise SessionError(409, "OPERATION_IN_PROGRESS", "当前会话已有正在推进的操作，请稍候。")

        recentTurns = (await connection.execute(
            select(interviewTurns)
            .where(interviewTurns.c.sessionId == sessionId)
            .order_by(interviewTurns.c.turnNumber.desc())
            .limit(2)
        )).mappings().all()
        if len(recentTurns) < 2 or recentTurns[0]["answerStatus"] != "pending":
            raise SessionError(409, "NO_PREVIOUS_TURN", "当前已是第 1 题，没有可返回的上一题。")

        prevTurn = dict(recentTurns[1])
        generation = int(sessionRow["version"]) + 1
        await connection.execute(insert(sessionOperations).values(
            operationId=operationId,
            sessionId=sessionId,
            userId=userId,
            idempotencyKey=payload.idempotencyKey,
            commandType="rewind",
            requestHash=requestFingerprint,
            status="running",
            generation=generation,
            leaseUntil=now + timedelta(seconds=leaseSeconds),
        ))
        threadId = sessionRow["threadId"]

    # 阶段 B：事务外通过 LangGraph 官方检查点历史定位上一题中断点并干净分叉，保留真实 modelCallsUsed。
    config = {"configurable": {"thread_id": threadId}}
    targetQuestionIdStr = str(prevTurn["questionId"])
    try:
        currentSnap = await graph.aget_state(config)
        currentModelCalls = int((currentSnap.values or {}).get("modelCallsUsed") or 0)
        targetSnap = None
        async for snap in graph.aget_state_history(config):
            pending = (snap.values or {}).get("pendingQuestion") or {}
            if str(pending.get("questionId") or "") == targetQuestionIdStr and tuple(snap.next) == ("waitForAction",):
                targetSnap = snap
                break
        if targetSnap is None:
            raise SessionError(409, "REWIND_UNAVAILABLE", "无法定位上一题的检查点，请继续当前作答。")

        rewoundValues = dict(targetSnap.values)
        rewoundValues["modelCallsUsed"] = max(int(rewoundValues.get("modelCallsUsed") or 0), currentModelCalls)
        forkConfig = await graph.aupdate_state(targetSnap.config, rewoundValues, as_node="generateQuestion")
        await graph.ainvoke(None, forkConfig)
        latestSnap = await graph.aget_state(config)
        values = latestSnap.values
        restoredPending = values.get("pendingQuestion")
    except SessionError:
        async with engine.begin() as connection:
            await connection.execute(
                update(sessionOperations)
                .where(sessionOperations.c.operationId == operationId)
                .values(status="failed", errorCode="REWIND_UNAVAILABLE", leaseUntil=None, updatedAt=func.now())
            )
        raise
    except Exception:
        async with engine.begin() as connection:
            await connection.execute(
                update(sessionOperations)
                .where(sessionOperations.c.operationId == operationId)
                .values(status="failed", errorCode="REWIND_FAILED", leaseUntil=None, updatedAt=func.now())
            )
        raise SessionError(503, "REWIND_FAILED", "返回上一题时遇到异常，请稍后重试。") from None

    # 阶段 C：短事务清理当前未答新题、将上一题恢复为 pending 并推进会话版本号。
    planData = {
        "limits": values.get("limits") or defaultLimits,
        "topics": values.get("topics") or [],
        "pendingQuestion": restoredPending,
    }
    async with engine.begin() as connection:
        await connection.execute(
            delete(interviewTurns).where(
                interviewTurns.c.sessionId == sessionId,
                interviewTurns.c.turnNumber > int(prevTurn["turnNumber"]),
            )
        )
        await connection.execute(
            update(interviewTurns)
            .where(interviewTurns.c.turnId == prevTurn["turnId"])
            .values(
                answerStatus="pending",
                answerText=None,
                evaluation=None,
                answeredAt=None,
            )
        )
        await connection.execute(
            update(interviewSessions)
            .where(interviewSessions.c.sessionId == sessionId, interviewSessions.c.userId == userId)
            .values(
                plan=planData,
                status="awaitingAnswer",
                currentQuestionId=prevTurn["questionId"],
                currentTurnNumber=int(prevTurn["turnNumber"]),
                version=generation,
                stopReason=None,
                updatedAt=func.now(),
            )
        )
        await connection.execute(
            update(sessionOperations)
            .where(sessionOperations.c.operationId == operationId)
            .values(
                status="succeeded",
                resultTurnNumber=int(prevTurn["turnNumber"]),
                leaseUntil=None,
                updatedAt=func.now(),
            )
        )
        updatedSession = (await connection.execute(
            select(interviewSessions).where(
                interviewSessions.c.sessionId == sessionId,
                interviewSessions.c.userId == userId,
            )
        )).mappings().one()

    return buildSessionView(
        dict(updatedSession),
        pendingQuestion=restoredPending,
        draftAnswerText=prevTurn.get("answerText"),
    )


async def cleanupSessionCheckpoints(checkpointer, threadIds: list[str]) -> None:
    """删除项目或简历后同步清理对应 LangGraph 线程检查点。"""
    if checkpointer is None or not threadIds:
        return
    deleteThread = getattr(checkpointer, "adelete_thread", None)
    if deleteThread is None:
        return
    for threadId in threadIds:
        try:
            await deleteThread(threadId)
        except Exception as error:
            sessionLogger.warning("清理诊断图检查点失败 threadId=%s reason=%s", threadId, type(error).__name__)
