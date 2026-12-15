from asyncio import CancelledError, timeout
from contextlib import asynccontextmanager, suppress
from uuid import UUID, uuid4

from fastapi import FastAPI, HTTPException, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from langgraph.checkpoint.postgres.aio import AsyncPostgresSaver
from langgraph.types import Command
from psycopg import Error as CheckpointError
from sqlalchemy import insert, select
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.ext.asyncio import create_async_engine

from app.admin.adminAuth import AdminSessionStore
from app.admin.adminRoutes import router as adminRouter
from app.auth.authRoutes import router as authRouter
from app.auth.authSessionStore import PostgresSessionStore
from app.storage.checkpoint import openCheckpointPool
from app.contracts import AnswerRequest, ErrorResponse, Question, SessionView
from app.storage.database import demoSessions, getBusinessUrl
from app.interview.diagnosisGraph import buildDiagnosisGraph
from app.interview.interviewGraph import buildGraph
from app.interview.reportWorker import recoverPendingReportTasks, startReportRecoveryLoop
from app.interview.sessionRoutes import router as sessionRouter
from app.payments.paymentRoutes import router as paymentRouter
from app.payments.paymentWorker import startPaymentRecoveryLoop, startRechargeRecoveryLoop
from app.points.pointRoutes import router as pointRouter
from app.projects.claimRoutes import router as claimRouter
from app.projects.projectParseRoutes import router as projectParseRouter
from app.projects.projectReadRoutes import router as projectReadRouter
from app.projects.projectWriteRoutes import router as projectWriteRouter
from app.projects.resumeGroupRoutes import router as resumeGroupRouter
from app.projects.resumeParseRoutes import router as resumeParseRouter
from app.site.siteRoutes import router as siteRouter

sessionErrors = {
    404: {"model": ErrorResponse},
    409: {"model": ErrorResponse},
    422: {"model": ErrorResponse},
}


@asynccontextmanager
async def lifespan(app: FastAPI):
    engine = create_async_engine(getBusinessUrl())
    try:
        async with openCheckpointPool() as pool:
            await pool.wait()
            checkpointer = AsyncPostgresSaver(pool)
            app.state.engine = engine
            app.state.checkpointer = checkpointer
            app.state.graph = buildGraph(checkpointer)
            app.state.diagnosisGraph = buildDiagnosisGraph(checkpointer)
            await recoverPendingReportTasks(engine, includeFresh=True)
            recoveryTask = startReportRecoveryLoop(engine)
            paymentRecoveryTask = startPaymentRecoveryLoop(engine)
            rechargeRecoveryTask = startRechargeRecoveryLoop(engine)
            try:
                yield
            finally:
                recoveryTask.cancel()
                paymentRecoveryTask.cancel()
                rechargeRecoveryTask.cancel()
                with suppress(CancelledError):
                    await rechargeRecoveryTask
    finally:
        await engine.dispose()


app = FastAPI(title="CodeProbe", lifespan=lifespan)
app.state.authStore = PostgresSessionStore(lambda: app.state.engine)
app.state.adminStore = AdminSessionStore(lambda: app.state.engine)
app.include_router(authRouter)
app.include_router(adminRouter)
app.include_router(projectParseRouter)
app.include_router(resumeParseRouter)
app.include_router(projectWriteRouter)
app.include_router(projectReadRouter)
app.include_router(claimRouter)
app.include_router(resumeGroupRouter)
app.include_router(sessionRouter)
app.include_router(paymentRouter)
app.include_router(pointRouter)
app.include_router(siteRouter)


def errorResponse(statusCode: int, code: str, message: str) -> JSONResponse:
    body = ErrorResponse(code=code, message=message, requestId=str(uuid4()))
    return JSONResponse(status_code=statusCode, content=body.model_dump())


@app.exception_handler(HTTPException)
async def handleHttpError(request: Request, error: HTTPException):
    code = "SESSION_NOT_FOUND" if error.status_code == 404 else "SESSION_CONFLICT"
    return errorResponse(error.status_code, code, error.detail)


@app.exception_handler(RequestValidationError)
async def handleValidationError(request: Request, error: RequestValidationError):
    return errorResponse(422, "INVALID_INPUT", "会话、题目标识或答案格式无效。")


def getGraphConfig(threadId: str):
    return {"configurable": {"thread_id": threadId}}


async def loadThread(connection, sessionId: UUID, *, forUpdate: bool = False):
    statement = select(demoSessions.c.threadId).where(demoSessions.c.sessionId == sessionId)
    if forUpdate:
        statement = statement.with_for_update()
    threadId = await connection.scalar(statement)
    if threadId is None:
        raise HTTPException(404, "验证会话不存在。")
    return getGraphConfig(threadId)


async def readSession(graph, sessionId: UUID, config) -> SessionView:
    snapshot = await graph.aget_state(config)
    if "question" not in snapshot.values:
        raise HTTPException(409, "验证会话没有可恢复的题目。")
    return SessionView(
        sessionId=sessionId,
        status="awaitingAnswer" if snapshot.next else "completed",
        question=Question.model_validate(snapshot.values["question"]),
    )


@app.get("/api/m0/health", response_model=dict[str, bool], responses={503: {"model": dict[str, bool]}})
async def getHealth(request: Request) -> dict[str, bool] | JSONResponse:
    try:
        # 在 Compose 探针的 2 秒请求超时前给出结果。
        async with timeout(1.5):
            async with request.app.state.engine.connect() as connection:
                await connection.execute(select(demoSessions.c.sessionId).limit(1))
            # 保留线程只作探针读取；没有检查点是正常结果，不运行图。
            await request.app.state.graph.aget_state(getGraphConfig("m0HealthProbe"))
    except (SQLAlchemyError, CheckpointError, TimeoutError):
        return JSONResponse(status_code=503, content={"ready": False})
    return {"ready": True}


@app.post("/api/m0/sessions", status_code=201, responses=sessionErrors)
async def createSession(request: Request) -> SessionView:
    sessionId, threadId = uuid4(), str(uuid4())
    graph = request.app.state.graph
    config = getGraphConfig(threadId)
    await graph.ainvoke({}, config)
    async with request.app.state.engine.begin() as connection:
        await connection.execute(insert(demoSessions).values(sessionId=sessionId, threadId=threadId))
    return await readSession(graph, sessionId, config)


@app.get("/api/m0/sessions/{sessionId}", responses=sessionErrors)
async def getSession(sessionId: UUID, request: Request) -> SessionView:
    async with request.app.state.engine.connect() as connection:
        config = await loadThread(connection, sessionId)
    return await readSession(request.app.state.graph, sessionId, config)


@app.post("/api/m0/sessions/{sessionId}/answer", responses=sessionErrors)
async def submitAnswer(sessionId: UUID, answer: AnswerRequest, request: Request) -> SessionView:
    graph = request.app.state.graph
    # 仅串行化 M0 的无模型恢复路径，不作为后续业务幂等方案。
    async with request.app.state.engine.begin() as connection:
        config = await loadThread(connection, sessionId, forUpdate=True)
        session = await readSession(graph, sessionId, config)
        if session.status != "awaitingAnswer" or session.question.questionId != answer.questionId:
            raise HTTPException(409, "题目已完成或与当前待答题不匹配。")
        await graph.ainvoke(Command(resume=answer.answerText), config)
        return await readSession(graph, sessionId, config)
