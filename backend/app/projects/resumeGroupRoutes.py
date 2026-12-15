"""按已认证账号读取简历版本分组与重命名版本。"""

from logging import getLogger
from typing import Annotated
from uuid import UUID, uuid4

from fastapi import APIRouter, Depends, Request, Response
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from fastapi.routing import APIRoute
from sqlalchemy import delete, func, select, update
from sqlalchemy.exc import SQLAlchemyError

from app.auth.authRoutes import AuthFailure, PublicUser, checkOrigin, requireCurrentUser
from app.contracts import ErrorResponse
from app.interview.interviewTables import diagnosisReports, interviewSessions
from app.interview.sessionService import cleanupSessionCheckpoints
from app.points.pointService import refundUndeliveredReportsForProjectsInTx
from app.projects.claimExtractor import isProjectExtracting
from app.projects.projectReadModels import ProjectListItem
from app.projects.projectTables import projectClaims, projects, resumes
from app.projects.resumeGroupModels import (
    ResumeGroupItem, ResumeRenameInput, ResumeRenameResult, ResumeWorkspaceResult, ResumeWorkspaceSummary,
)

resumeGroupLogger = getLogger("uvicorn.error.resumeGroup")
readErrors = {code: {"model": ErrorResponse} for code in (401, 503)}
writeErrors = {code: {"model": ErrorResponse} for code in (401, 403, 404, 422, 503)}


def resumeGroupError(statusCode: int, code: str, message: str) -> JSONResponse:
    """构造不含业务原文或数据库异常详情的公开错误。"""
    body = ErrorResponse(code=code, message=message, requestId=str(uuid4()))
    return JSONResponse(status_code=statusCode, content=body.model_dump())


class ResumeGroupRoute(APIRoute):
    """统一简历分组读写错误并禁用缓存。"""

    def get_route_handler(self):
        runRoute = super().get_route_handler()

        async def handleResumeGroup(request: Request) -> Response:
            try:
                response = await runRoute(request)
            except AuthFailure as error:
                response = resumeGroupError(error.statusCode, error.code, error.message)
            except RequestValidationError:
                response = resumeGroupError(422, "INVALID_RESUME_INPUT", "请检查简历名称格式。")
            except SQLAlchemyError as error:
                resumeGroupLogger.warning("简历分组请求失败 method=%s reason=%s", request.method, type(error).__name__)
                response = resumeGroupError(503, "RESUME_GROUP_UNAVAILABLE", "暂时无法访问简历与项目，请稍后重试。")
            response.headers["Cache-Control"] = "no-store"
            return response

        return handleResumeGroup


router = APIRouter(prefix="/api/v1/resumes", route_class=ResumeGroupRoute, tags=["简历分组"])


@router.get("", response_model=ResumeWorkspaceResult, responses=readErrors)
async def listResumes(
    request: Request,
    user: Annotated[PublicUser, Depends(requireCurrentUser)],
) -> ResumeWorkspaceResult:
    """按创建时间倒序返回当前账号的所有简历版本及其旗下项目摘要。"""
    resumeQuery = (
        select(
            resumes.c.resumeId, resumes.c.resumeName, resumes.c.sourceType,
            resumes.c.createdAt, resumes.c.updatedAt,
        )
        .where(resumes.c.userId == user.userId)
        .order_by(resumes.c.createdAt.desc(), resumes.c.resumeId.desc())
    )
    projectQuery = (
        select(
            projects.c.projectId, projects.c.resumeId, projects.c.projectName,
            projects.c.techStack, projects.c.revision, projects.c.updatedAt,
        )
        .where(projects.c.userId == user.userId)
        .order_by(projects.c.updatedAt.desc(), projects.c.projectId.desc())
    )
    async with request.app.state.engine.connect() as connection:
        resumeRows = (await connection.execute(resumeQuery)).mappings().all()
        projectRows = (await connection.execute(projectQuery)).mappings().all()
        readyKeys: set[tuple[UUID, int]] = set()
        if projectRows:
            claimRows = (await connection.execute(
                select(projectClaims.c.projectId, projectClaims.c.projectRevision)
                .where(
                    projectClaims.c.userId == user.userId,
                    projectClaims.c.projectId.in_([row["projectId"] for row in projectRows]),
                )
                .distinct()
            )).mappings().all()
            readyKeys = {(row["projectId"], int(row["projectRevision"])) for row in claimRows}
        inProgressSessions = int(await connection.scalar(
            select(func.count(interviewSessions.c.sessionId)).where(
                interviewSessions.c.userId == user.userId,
                interviewSessions.c.status == "awaitingAnswer",
            )
        ) or 0)
        reportCount = int(await connection.scalar(
            select(func.count(diagnosisReports.c.reportId)).where(
                diagnosisReports.c.userId == user.userId,
            )
        ) or 0)

    grouped: dict[UUID, list[ProjectListItem]] = {row["resumeId"]: [] for row in resumeRows}
    manualProjects: list[ProjectListItem] = []
    for row in projectRows:
        projectId = row["projectId"]
        revision = int(row.get("revision", 1))
        if (projectId, revision) in readyKeys:
            claimStatus = "ready"
        elif isProjectExtracting(projectId):
            claimStatus = "extracting"
        else:
            claimStatus = "empty"
        item = ProjectListItem.model_validate(dict(row) | {"claimStatus": claimStatus})
        resumeId = row["resumeId"]
        if resumeId is not None and resumeId in grouped:
            grouped[resumeId].append(item)
        else:
            manualProjects.append(item)

    items = [
        ResumeGroupItem(
            resumeId=row["resumeId"],
            resumeName=row["resumeName"],
            sourceType=row["sourceType"],
            createdAt=row["createdAt"],
            updatedAt=row["updatedAt"],
            projects=grouped[row["resumeId"]],
        )
        for row in resumeRows
    ]
    return ResumeWorkspaceResult(
        resumes=items,
        manualProjects=manualProjects,
        summary=ResumeWorkspaceSummary(
            totalProjects=len(projectRows),
            inProgressSessions=inProgressSessions,
            reportCount=reportCount,
        ),
    )


@router.patch(
    "/{resumeId}",
    response_model=ResumeRenameResult,
    dependencies=[Depends(checkOrigin)],
    responses=writeErrors,
)
async def renameResume(
    resumeId: UUID,
    payload: ResumeRenameInput,
    request: Request,
    user: Annotated[PublicUser, Depends(requireCurrentUser)],
) -> ResumeRenameResult | JSONResponse:
    """只允许本人重命名自己的简历版本；不存在或不属于本人统一返回 404。"""
    async with request.app.state.engine.begin() as connection:
        row = (await connection.execute(
            update(resumes)
            .where(resumes.c.resumeId == resumeId, resumes.c.userId == user.userId)
            .values(resumeName=payload.resumeName, updatedAt=func.now())
            .returning(resumes.c.resumeId, resumes.c.resumeName, resumes.c.updatedAt)
        )).mappings().one_or_none()
    if row is None:
        return resumeGroupError(404, "RESUME_NOT_FOUND", "简历版本不存在。")
    return ResumeRenameResult.model_validate(row)


@router.delete(
    "/{resumeId}",
    status_code=204,
    dependencies=[Depends(checkOrigin)],
    responses=writeErrors,
)
async def deleteResume(
    resumeId: UUID,
    request: Request,
    user: Annotated[PublicUser, Depends(requireCurrentUser)],
) -> Response:
    """在同一事务内删除当前用户的简历版本及其关联的全部项目。"""
    threadIds: list[str] = []
    checkpointer = getattr(request.app.state, "checkpointer", None)
    async with request.app.state.engine.begin() as connection:
        exists = await connection.scalar(
            select(resumes.c.resumeId).where(
                resumes.c.resumeId == resumeId,
                resumes.c.userId == user.userId,
            )
        )
        if exists is None:
            return resumeGroupError(404, "RESUME_NOT_FOUND", "简历版本不存在。")
        projectRows = (await connection.execute(
            select(projects.c.projectId).where(
                projects.c.resumeId == resumeId,
                projects.c.userId == user.userId,
            )
        )).mappings().all()
        projectIds = [row["projectId"] for row in projectRows]
        if projectIds:
            # 删除简历及旗下项目前，同事务退回所有未交付报告已扣积分并归还活动名额。
            await refundUndeliveredReportsForProjectsInTx(
                connection, userId=user.userId, projectIds=projectIds,
            )
            if checkpointer is not None:
                threadRows = (await connection.execute(
                    select(interviewSessions.c.threadId).where(
                        interviewSessions.c.projectId.in_(projectIds),
                        interviewSessions.c.userId == user.userId,
                    )
                )).mappings().all()
                threadIds = [row["threadId"] for row in threadRows]
        await connection.execute(
            delete(projects).where(
                projects.c.resumeId == resumeId,
                projects.c.userId == user.userId,
            )
        )
        await connection.execute(
            delete(resumes).where(
                resumes.c.resumeId == resumeId,
                resumes.c.userId == user.userId,
            )
        )
    await cleanupSessionCheckpoints(checkpointer, threadIds)
    return Response(status_code=204)
