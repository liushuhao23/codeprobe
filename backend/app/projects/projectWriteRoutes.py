"""项目经历的批量保存与单条条件更新。"""

from logging import getLogger
from typing import Annotated
from uuid import UUID, uuid4

from fastapi import APIRouter, Depends, Request, Response
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from fastapi.routing import APIRoute
from sqlalchemy import delete, func, insert, select, update
from sqlalchemy.exc import SQLAlchemyError

from app.auth.authRoutes import AuthFailure, PublicUser, checkOrigin, requireCurrentUser
from app.contracts import ErrorResponse
from app.interview.interviewTables import interviewSessions
from app.interview.sessionService import cleanupSessionCheckpoints
from app.points.pointService import refundUndeliveredReportsForProjectsInTx
from app.projects.claimExtractor import scheduleClaimExtraction
from app.projects.projectTables import projects, resumes
from app.projects.projectWriteModels import ProjectBatchInput, ProjectBatchResult, ProjectUpdateInput, ProjectWriteResult

writeLogger = getLogger("uvicorn.error.projectWrite")
commonErrors = {code: {"model": ErrorResponse} for code in (401, 403, 422, 503)}


def writeError(statusCode: int, code: str, message: str) -> JSONResponse:
    """构造不含项目原文或数据库详情的公开错误。"""
    body = ErrorResponse(code=code, message=message, requestId=str(uuid4()))
    return JSONResponse(status_code=statusCode, content=body.model_dump())


class ProjectWriteRoute(APIRoute):
    """统一项目写入错误并禁止缓存。"""

    def get_route_handler(self):
        """保留认证错误码，不回传输入内容或数据库异常。"""
        runRoute = super().get_route_handler()

        async def handleWrite(request: Request) -> Response:
            """映射写入失败并返回统一响应。"""
            try:
                response = await runRoute(request)
            except AuthFailure as error:
                response = writeError(error.statusCode, error.code, error.message)
            except RequestValidationError:
                response = writeError(422, "INVALID_PROJECT_INPUT", "请检查项目字段、批量条数或修订号。")
            except SQLAlchemyError as error:
                response = writeError(503, "PROJECT_WRITE_UNAVAILABLE", "暂时无法保存项目，请稍后重试。")
                writeLogger.warning("项目写入失败 method=%s reason=%s", request.method, type(error).__name__)
            response.headers["Cache-Control"] = "no-store"
            return response

        return handleWrite


router = APIRouter(
    prefix="/api/v1/projects", route_class=ProjectWriteRoute,
    tags=["项目写入"], dependencies=[Depends(checkOrigin)],
)


@router.post("/batch", status_code=201, responses=commonErrors)
async def createProjects(
    payload: ProjectBatchInput, request: Request, user: Annotated[PublicUser, Depends(requireCurrentUser)],
) -> ProjectBatchResult:
    """为会话用户在一个事务内插入整批项目，按请求顺序返回结果；简历导入时同步创建版本容器。"""
    resumeId = uuid4() if (payload.resumeName is not None or payload.sourceType == "resumeImport") else None
    rows = [
        item.model_dump() | {"projectId": uuid4(), "userId": user.userId, "resumeId": resumeId}
        for item in payload.projects
    ]
    async with request.app.state.engine.begin() as connection:
        if resumeId is not None:
            await connection.execute(insert(resumes).values(
                resumeId=resumeId,
                userId=user.userId,
                resumeName=payload.resumeName or "前端简历",
                sourceType=payload.sourceType or "resumeImport",
            ))
        await connection.execute(insert(projects), rows)
    scheduleClaimExtraction(
        request.app.state.engine,
        user.userId,
        [(row["projectId"], 1) for row in rows],
    )
    return ProjectBatchResult(
        projects=[ProjectWriteResult(projectId=row["projectId"], revision=1) for row in rows],
        resumeId=resumeId,
    )


@router.patch(
    "/{projectId}", response_model=ProjectWriteResult,
    responses=commonErrors | {404: {"model": ErrorResponse}, 409: {"model": ErrorResponse}},
)
async def updateProject(
    projectId: UUID, payload: ProjectUpdateInput, request: Request,
    user: Annotated[PublicUser, Depends(requireCurrentUser)],
) -> ProjectWriteResult | JSONResponse:
    """原子匹配归属和旧修订号，只更新指定字段并返回新修订号。"""
    ownerFilter = (projects.c.projectId == projectId, projects.c.userId == user.userId)
    changes = payload.model_dump(exclude_unset=True, exclude={"expectedRevision"})
    async with request.app.state.engine.begin() as connection:
        revision = await connection.scalar(
            update(projects).where(*ownerFilter, projects.c.revision == payload.expectedRevision)
            .values(**changes, revision=projects.c.revision + 1, updatedAt=func.now())
            .returning(projects.c.revision)
        )
        if revision is None:
            exists = await connection.scalar(select(projects.c.projectId).where(*ownerFilter))
            if exists is None:
                return writeError(404, "PROJECT_NOT_FOUND", "项目不存在。")
            return writeError(409, "PROJECT_REVISION_CONFLICT", "项目已更新，请重新读取后再编辑。")
    scheduleClaimExtraction(request.app.state.engine, user.userId, [(projectId, int(revision))])
    return ProjectWriteResult(projectId=projectId, revision=revision)


@router.delete(
    "/{projectId}", status_code=204,
    responses=commonErrors | {404: {"model": ErrorResponse}},
)
async def deleteProject(
    projectId: UUID, request: Request, user: Annotated[PublicUser, Depends(requireCurrentUser)],
) -> Response:
    """只允许本人删除自己的项目；同步清理关联诊断会话的图检查点。"""
    threadIds: list[str] = []
    checkpointer = getattr(request.app.state, "checkpointer", None)
    async with request.app.state.engine.begin() as connection:
        # 删除项目前同事务退回所有“已扣分但报告尚未交付”的积分并归还活动名额，防止级联删除吞掉积分。
        await refundUndeliveredReportsForProjectsInTx(
            connection, userId=user.userId, projectIds=[projectId],
        )
        if checkpointer is not None:
            threadIds = list((await connection.scalars(
                select(interviewSessions.c.threadId).where(
                    interviewSessions.c.projectId == projectId,
                    interviewSessions.c.userId == user.userId,
                )
            )).all())
        deletedId = await connection.scalar(
            delete(projects)
            .where(projects.c.projectId == projectId, projects.c.userId == user.userId)
            .returning(projects.c.projectId)
        )
    if deletedId is None:
        return writeError(404, "PROJECT_NOT_FOUND", "项目不存在。")
    await cleanupSessionCheckpoints(checkpointer, threadIds)
    return Response(status_code=204)
