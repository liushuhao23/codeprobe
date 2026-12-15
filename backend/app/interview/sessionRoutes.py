"""诊断会话与按天 Token 统计的 HTTP 接口。"""

from asyncio import CancelledError, Task, create_task, shield, sleep
from datetime import date
from json import dumps
from logging import getLogger
from typing import Annotated, AsyncIterator
from uuid import UUID, uuid4

from fastapi import APIRouter, Depends, Query, Request, Response
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse, StreamingResponse
from fastapi.routing import APIRoute
from sqlalchemy.exc import SQLAlchemyError

from app.auth.authRoutes import AuthFailure, PublicUser, checkOrigin, requireCurrentUser
from app.contracts import ErrorResponse
from app.interview.reportModels import ReportStatusResponse
from app.interview.reportWorker import (
    getSessionReportStatus, retryReportOperationInTx, scheduleReportTask,
)
from app.interview.sessionModels import (
    DailyUsageResult, SessionActionInput, SessionCreateInput, SessionListResult,
    SessionRewindInput, SessionTurnsResult, SessionView,
)
from app.interview.sessionService import (
    SessionError, listSessionTurns, listUserSessions, loadSessionView,
    rewindPreviousTurn, startOrResumeSession, submitSessionAction,
)
from app.interview.usageTracker import logDailyUsage, summarizeDailyUsage
from app.points.pointModels import ReportRetryInput, ReportUnlockAck, ReportUnlockInput
from app.points.pointService import PointError, unlockSessionReportInTx

sessionRouteLogger = getLogger("uvicorn.error.sessionRoutes")
readErrors = {code: {"model": ErrorResponse} for code in (401, 404, 422, 503)}
writeErrors = {code: {"model": ErrorResponse} for code in (401, 403, 404, 409, 422, 503)}


def sessionErrorResponse(statusCode: int, code: str, message: str, *, extra: dict | None = None) -> JSONResponse:
    """构造不含内部线程号、提示词或原文的统一错误响应。"""
    body = ErrorResponse(code=code, message=message, requestId=str(uuid4())).model_dump()
    if extra:
        body.update(extra)
    return JSONResponse(status_code=statusCode, content=body)


class SessionRoute(APIRoute):
    """统一诊断会话接口错误映射并禁用缓存。"""

    def get_route_handler(self):
        """包装诊断会话路由，统一映射业务异常、数据库异常并附加防缓存头。"""
        runRoute = super().get_route_handler()

        async def handleSessionRequest(request: Request) -> Response:
            """执行原路由并在异常时转换为安全公开错误响应。"""
            try:
                response = await runRoute(request)
            except AuthFailure as error:
                response = sessionErrorResponse(error.statusCode, error.code, error.message)
            except SessionError as error:
                response = sessionErrorResponse(error.statusCode, error.code, error.message)
            except PointError as error:
                response = sessionErrorResponse(error.statusCode, error.code, error.message, extra=error.extra)
            except RequestValidationError:
                response = sessionErrorResponse(422, "INVALID_SESSION_INPUT", "会话请求参数无效，请检查后重试。")
            except SQLAlchemyError as error:
                sessionRouteLogger.warning("诊断会话数据库异常 method=%s reason=%s", request.method, type(error).__name__)
                response = sessionErrorResponse(503, "SESSION_UNAVAILABLE", "诊断服务暂时不可用，请稍后重试。")
            response.headers["Cache-Control"] = "no-store"
            return response

        return handleSessionRequest


router = APIRouter(prefix="/api/v1", route_class=SessionRoute, tags=["深度诊断会话"])


@router.post(
    "/sessions",
    response_model=SessionView,
    dependencies=[Depends(checkOrigin)],
    responses=writeErrors,
)
async def createSession(
    payload: SessionCreateInput,
    request: Request,
    user: Annotated[PublicUser, Depends(requireCurrentUser)],
) -> SessionView:
    """发起项目深度诊断或自动恢复进行中会话。"""
    return await startOrResumeSession(
        request.app.state.engine,
        getattr(request.app.state, "diagnosisGraph", None),
        userId=user.userId,
        payload=payload,
    )


@router.get("/sessions", response_model=SessionListResult, responses=readErrors)
async def getSessions(
    request: Request,
    user: Annotated[PublicUser, Depends(requireCurrentUser)],
    projectId: UUID | None = Query(default=None),
    resumeId: UUID | None = Query(default=None),
) -> SessionListResult:
    """返回当前用户的历史诊断会话列表，支持按项目或简历过滤。"""
    items = await listUserSessions(
        request.app.state.engine,
        userId=user.userId,
        projectId=projectId,
        resumeId=resumeId,
    )
    return SessionListResult(sessions=items)


@router.get(
    "/sessions/{sessionId}/report",
    response_model=ReportStatusResponse,
    responses=readErrors,
)
async def getSessionReport(
    sessionId: UUID,
    request: Request,
    user: Annotated[PublicUser, Depends(requireCurrentUser)],
) -> ReportStatusResponse:
    """严格只读查询本场报告状态、报价或已解锁报告正文，不扣分、不触发模型。"""
    return await getSessionReportStatus(
        request.app.state.engine,
        userId=user.userId,
        sessionId=sessionId,
    )


@router.post(
    "/sessions/{sessionId}/report/unlock",
    response_model=ReportUnlockAck,
    dependencies=[Depends(checkOrigin)],
    responses=writeErrors,
)
async def unlockSessionReport(
    sessionId: UUID,
    payload: ReportUnlockInput,
    request: Request,
    response: Response,
    user: Annotated[PublicUser, Depends(requireCurrentUser)],
) -> ReportUnlockAck:
    """确认报价并同事务扣分、占活动名额、写权益及登记报告生成任务（旧版权益免费生成）。"""
    ack, shouldDispatch = await unlockSessionReportInTx(
        request.app.state.engine,
        userId=user.userId,
        sessionId=sessionId,
        quoteToken=payload.quoteToken,
        idempotencyKey=payload.idempotencyKey,
    )
    if shouldDispatch and ack.operationId is not None:
        scheduleReportTask(
            request.app.state.engine,
            userId=user.userId,
            sessionId=sessionId,
            operationId=ack.operationId,
            retryFallback=False,
        )
    response.status_code = 202 if ack.status == "generating" else 200
    return ack


@router.post(
    "/sessions/{sessionId}/report/retry",
    response_model=ReportUnlockAck,
    dependencies=[Depends(checkOrigin)],
    responses=writeErrors,
)
async def retrySessionReport(
    sessionId: UUID,
    payload: ReportRetryInput,
    request: Request,
    response: Response,
    user: Annotated[PublicUser, Depends(requireCurrentUser)],
) -> ReportUnlockAck:
    """对已获权益的可重试任务或降级简版发起免费重试升级，不二次扣分。"""
    ack, shouldDispatch, isUpgradeFallback = await retryReportOperationInTx(
        request.app.state.engine,
        userId=user.userId,
        sessionId=sessionId,
        idempotencyKey=payload.idempotencyKey,
        targetOperationId=payload.operationId,
    )
    if shouldDispatch and ack.operationId is not None:
        scheduleReportTask(
            request.app.state.engine,
            userId=user.userId,
            sessionId=sessionId,
            operationId=ack.operationId,
            retryFallback=isUpgradeFallback,
        )
    response.status_code = 202 if ack.status == "generating" else 200
    return ack


@router.get("/sessions/{sessionId}", response_model=SessionView, responses=readErrors)
async def getSessionDetail(
    sessionId: UUID,
    request: Request,
    user: Annotated[PublicUser, Depends(requireCurrentUser)],
) -> SessionView:
    """只读获取会话状态、当前待答题与累计 Token 统计（刷新恢复专用）。"""
    return await loadSessionView(request.app.state.engine, userId=user.userId, sessionId=sessionId)


@router.get("/sessions/{sessionId}/turns", response_model=SessionTurnsResult, responses=readErrors)
async def getSessionTurns(
    sessionId: UUID,
    request: Request,
    user: Annotated[PublicUser, Depends(requireCurrentUser)],
) -> SessionTurnsResult:
    """按题序返回会话的全部可见问答历史。"""
    turns = await listSessionTurns(request.app.state.engine, userId=user.userId, sessionId=sessionId)
    return SessionTurnsResult(sessionId=sessionId, turns=turns)


@router.post(
    "/sessions/{sessionId}/actions",
    response_model=SessionView,
    dependencies=[Depends(checkOrigin)],
    responses=writeErrors,
)
async def postSessionAction(
    sessionId: UUID,
    payload: SessionActionInput,
    request: Request,
    user: Annotated[PublicUser, Depends(requireCurrentUser)],
) -> SessionView:
    """提交回答、跳过本题或提前结束，返回最新会话快照与下一题。"""
    return await submitSessionAction(
        request.app.state.engine,
        getattr(request.app.state, "diagnosisGraph", None),
        userId=user.userId,
        sessionId=sessionId,
        payload=payload,
    )


@router.post(
    "/sessions/{sessionId}/rewind",
    response_model=SessionView,
    dependencies=[Depends(checkOrigin)],
    responses=writeErrors,
)
async def postSessionRewind(
    sessionId: UUID,
    payload: SessionRewindInput,
    request: Request,
    user: Annotated[PublicUser, Depends(requireCurrentUser)],
) -> SessionView:
    """返回上一题重新编辑作答：撤销当前未答新题、回溯图检查点并带回原回答草稿。"""
    return await rewindPreviousTurn(
        request.app.state.engine,
        getattr(request.app.state, "diagnosisGraph", None),
        userId=user.userId,
        sessionId=sessionId,
        payload=payload,
    )


def formatSseEvent(event: str, data: dict) -> str:
    """将结构化事件编码为标准 Server-Sent Events 数据帧。"""
    return f"event: {event}\ndata: {dumps(data, ensure_ascii=False)}\n\n"


async def streamQuestionChunks(text: str, *, chunkSize: int = 8) -> AsyncIterator[str]:
    """将已通过服务端校验的题干按短片段流式推送，保证前端实时渲染体验。"""
    for start in range(0, len(text), chunkSize):
        yield formatSseEvent("delta", {"text": text[start:start + chunkSize]})
        await sleep(0.015)


shieldedStreamTasks: set[Task] = set()


async def runShieldedStreamStep(coro):
    """保护已发出的流式模型步骤不被客户端断连打断，确保落库、记账与租约释放完整收敛。"""
    task = create_task(coro)
    shieldedStreamTasks.add(task)

    def cleanup(doneTask: Task) -> None:
        shieldedStreamTasks.discard(doneTask)
        if not doneTask.cancelled():
            doneTask.exception()

    task.add_done_callback(cleanup)
    try:
        return await shield(task)
    except CancelledError:
        raise


@router.post(
    "/sessions/stream",
    dependencies=[Depends(checkOrigin)],
    responses=writeErrors,
)
async def createSessionStream(
    payload: SessionCreateInput,
    request: Request,
    user: Annotated[PublicUser, Depends(requireCurrentUser)],
) -> StreamingResponse:
    """以 SSE 流式返回开场阶段提示、首题文本片段与完整会话快照。"""

    async def eventGenerator() -> AsyncIterator[str]:
        """逐步推送开场状态、题干增量片段与最终快照。"""
        yield formatSseEvent("stage", {"stage": "preparing", "message": "正在读取项目经历与考察主题…"})
        try:
            view = await runShieldedStreamStep(startOrResumeSession(
                request.app.state.engine,
                getattr(request.app.state, "diagnosisGraph", None),
                userId=user.userId,
                payload=payload,
            ))
        except SessionError as error:
            yield formatSseEvent("error", {"code": error.code, "message": error.message})
            return
        except SQLAlchemyError as error:
            sessionRouteLogger.warning("流式创建会话数据库异常 reason=%s", type(error).__name__)
            yield formatSseEvent("error", {"code": "SESSION_UNAVAILABLE", "message": "诊断服务暂时不可用，请稍后重试。"})
            return

        if view.pendingQuestion is not None:
            yield formatSseEvent("stage", {"stage": "streaming", "message": "正在呈现深挖问题…"})
            async for frame in streamQuestionChunks(view.pendingQuestion.text):
                yield frame
        yield formatSseEvent("done", {"session": view.model_dump(mode="json")})

    return StreamingResponse(
        eventGenerator(),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-store", "X-Accel-Buffering": "no"},
    )


@router.post(
    "/sessions/{sessionId}/actions/stream",
    dependencies=[Depends(checkOrigin)],
    responses=writeErrors,
)
async def postSessionActionStream(
    sessionId: UUID,
    payload: SessionActionInput,
    request: Request,
    user: Annotated[PublicUser, Depends(requireCurrentUser)],
) -> StreamingResponse:
    """以 SSE 流式返回回答分析进度、下一题增量片段与最终会话快照。"""

    async def eventGenerator() -> AsyncIterator[str]:
        """按动作类型推送阶段文案、下一题流式片段及最终状态。"""
        stageText = (
            "正在分析你的回答并生成下一道追问…"
            if payload.action == "answer"
            else ("正在切换下一考察主题…" if payload.action == "skip" else "正在收口本场深度诊断…")
        )
        yield formatSseEvent("stage", {"stage": "processing", "message": stageText})
        try:
            view = await runShieldedStreamStep(submitSessionAction(
                request.app.state.engine,
                getattr(request.app.state, "diagnosisGraph", None),
                userId=user.userId,
                sessionId=sessionId,
                payload=payload,
            ))
        except SessionError as error:
            yield formatSseEvent("error", {"code": error.code, "message": error.message})
            return
        except SQLAlchemyError as error:
            sessionRouteLogger.warning("流式提交动作数据库异常 reason=%s", type(error).__name__)
            yield formatSseEvent("error", {"code": "SESSION_UNAVAILABLE", "message": "诊断服务暂时不可用，请稍后重试。"})
            return

        if view.pendingQuestion is not None:
            yield formatSseEvent("stage", {"stage": "streaming", "message": "正在呈现下一道追问…"})
            async for frame in streamQuestionChunks(view.pendingQuestion.text):
                yield frame
        yield formatSseEvent("done", {"session": view.model_dump(mode="json")})

    return StreamingResponse(
        eventGenerator(),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-store", "X-Accel-Buffering": "no"},
    )


@router.get("/usage/daily", response_model=DailyUsageResult, responses=readErrors)
async def getDailyUsage(
    request: Request,
    user: Annotated[PublicUser, Depends(requireCurrentUser)],
    targetDate: Annotated[date | None, Query(alias="date")] = None,
) -> DailyUsageResult:
    """按天汇总当前账号的 Agent Token 消耗（含按模型与按简历/项目明细，供后续管理端复用）。"""
    summary = await summarizeDailyUsage(
        request.app.state.engine,
        targetDate=targetDate,
        userId=user.userId,
    )
    logDailyUsage(summary)
    return DailyUsageResult.model_validate(summary)
