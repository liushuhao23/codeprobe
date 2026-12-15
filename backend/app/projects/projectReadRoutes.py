"""按已认证账号读取项目列表与项目详情。"""

from datetime import datetime, timezone
from logging import getLogger
from typing import Annotated
from uuid import UUID, uuid4

from fastapi import APIRouter, Depends, Query, Request, Response
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from fastapi.routing import APIRoute
from sqlalchemy import select, tuple_
from sqlalchemy.exc import SQLAlchemyError

from app.auth.authRoutes import AuthFailure, PublicUser, requireCurrentUser
from app.contracts import ErrorResponse
from app.projects.projectReadModels import ProjectDetail, ProjectListItem, ProjectListResult
from app.projects.projectTables import projects

readLogger = getLogger("uvicorn.error.projectRead")
commonErrors = {code: {"model": ErrorResponse} for code in (401, 422, 503)}
summaryColumns = (projects.c.projectId, projects.c.projectName, projects.c.techStack, projects.c.updatedAt)


def readError(statusCode: int, code: str, message: str) -> JSONResponse:
    """返回统一公开错误，不包含项目内容或数据库细节。"""
    body = ErrorResponse(code=code, message=message, requestId=str(uuid4()))
    return JSONResponse(status_code=statusCode, content=body.model_dump())


class ProjectReadRoute(APIRoute):
    """封装项目读取错误，并禁止缓存私人项目数据。"""

    def get_route_handler(self):
        """在读取接口范围内映射认证、参数和数据库错误。"""
        runRoute = super().get_route_handler()

        async def handleRead(request: Request) -> Response:
            """执行读取并统一添加禁止缓存响应头。"""
            try:
                response = await runRoute(request)
            except AuthFailure as error:
                response = readError(error.statusCode, error.code, error.message)
            except RequestValidationError:
                response = readError(422, "INVALID_PROJECT_QUERY", "项目标识或分页参数无效。")
            except SQLAlchemyError as error:
                readLogger.warning("项目读取失败 reason=%s", type(error).__name__)
                response = readError(503, "PROJECT_READ_UNAVAILABLE", "暂时无法读取项目，请稍后重试。")
            response.headers["Cache-Control"] = "no-store"
            return response

        return handleRead


router = APIRouter(prefix="/api/v1/projects", route_class=ProjectReadRoute, tags=["项目读取"])


def decodeProjectCursor(cursor: str) -> tuple[datetime, UUID] | None:
    """解析上一页末尾的排序键，拒绝无时区时间和无效项目标识。"""
    try:
        updatedAt, projectId = cursor.split("|", 1)
        timestamp = datetime.fromisoformat(updatedAt)
        if timestamp.tzinfo is None:
            return None
        return timestamp.astimezone(timezone.utc), UUID(projectId)
    except (ValueError, OverflowError):
        return None


@router.get("", response_model=ProjectListResult, responses=commonErrors)
async def listProjects(
    request: Request,
    user: Annotated[PublicUser, Depends(requireCurrentUser)],
    limit: Annotated[int, Query(ge=1, le=100)] = 20,
    cursor: Annotated[str | None, Query(min_length=1, max_length=100)] = None,
) -> ProjectListResult | JSONResponse:
    """按修改时间及项目标识倒序返回当前账号的一页项目摘要。"""
    statement = select(*summaryColumns).where(projects.c.userId == user.userId)
    if cursor is not None:
        boundary = decodeProjectCursor(cursor)
        if boundary is None:
            return readError(422, "INVALID_PROJECT_CURSOR", "项目分页游标无效。")
        statement = statement.where(tuple_(projects.c.updatedAt, projects.c.projectId) < boundary)
    statement = statement.order_by(projects.c.updatedAt.desc(), projects.c.projectId.desc()).limit(limit + 1)
    async with request.app.state.engine.connect() as connection:
        rows = (await connection.execute(statement)).mappings().all()

    items = [ProjectListItem.model_validate(row) for row in rows[:limit]]
    nextCursor = None
    if len(rows) > limit:
        last = items[-1]
        timestamp = last.updatedAt.astimezone(timezone.utc).isoformat().replace("+00:00", "Z")
        nextCursor = f"{timestamp}|{last.projectId}"
    return ProjectListResult(projects=items, nextCursor=nextCursor)


@router.get(
    "/{projectId}", response_model=ProjectDetail,
    responses=commonErrors | {404: {"model": ErrorResponse}},
)
async def getProject(
    projectId: UUID, request: Request, user: Annotated[PublicUser, Depends(requireCurrentUser)],
) -> ProjectDetail | JSONResponse:
    """只读取属于当前账号的项目；不存在或不属于本人均返回 404。"""
    statement = select(
        *summaryColumns, projects.c.projectDescription, projects.c.workContent,
        projects.c.workResults, projects.c.revision, projects.c.createdAt,
    ).where(projects.c.projectId == projectId, projects.c.userId == user.userId)
    async with request.app.state.engine.connect() as connection:
        row = (await connection.execute(statement)).mappings().one_or_none()
    if row is None:
        return readError(404, "PROJECT_NOT_FOUND", "项目不存在。")
    return ProjectDetail.model_validate(row)
