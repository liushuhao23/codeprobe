"""项目技术声明的读取与按需提取接口。"""

from logging import getLogger
from typing import Annotated
from uuid import UUID, uuid4

from fastapi import APIRouter, Depends, Request, Response
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from fastapi.routing import APIRoute
from sqlalchemy.exc import SQLAlchemyError

from app.auth.authRoutes import AuthFailure, PublicUser, checkOrigin, requireCurrentUser
from app.contracts import ErrorResponse
from app.projects.claimExtractor import (
    ClaimProjectNotFound, ClaimRevisionConflict, extractAndStoreProjectClaims,
    fetchProjectAndClaims, isProjectExtracting,
)
from app.projects.claimModels import ClaimExtractionInput, ProjectClaimItem, ProjectClaimsResult
from app.projects.projectParser import ProjectModelError

claimRouteLogger = getLogger("uvicorn.error.projectClaims")
readErrors = {code: {"model": ErrorResponse} for code in (401, 404, 422, 503)}
extractErrors = {code: {"model": ErrorResponse} for code in (401, 403, 404, 409, 422, 503, 504)}


def claimError(statusCode: int, code: str, message: str, *, requestId: str | None = None) -> JSONResponse:
    """返回不含原文或上游异常详情的统一错误响应。"""
    body = ErrorResponse(code=code, message=message, requestId=requestId or str(uuid4()))
    return JSONResponse(status_code=statusCode, content=body.model_dump())


class ClaimRoute(APIRoute):
    """统一技术声明读写与提取的异常映射，并禁用响应缓存。"""

    def get_route_handler(self):
        runRoute = super().get_route_handler()

        async def handleClaimRequest(request: Request) -> Response:
            try:
                response = await runRoute(request)
            except AuthFailure as error:
                response = claimError(error.statusCode, error.code, error.message)
            except RequestValidationError:
                response = claimError(422, "INVALID_CLAIM_INPUT", "请检查项目标识或声明请求参数。")
            except ClaimProjectNotFound:
                response = claimError(404, "PROJECT_NOT_FOUND", "项目不存在。")
            except ClaimRevisionConflict:
                response = claimError(409, "PROJECT_REVISION_CONFLICT", "项目已更新，请重新读取后再提取声明。")
            except ProjectModelError as error:
                requestId = str(uuid4())
                claimRouteLogger.warning(
                    "技术声明提取失败 requestId=%s stage=%s reason=%s",
                    requestId, error.stage, error.reason,
                )
                if error.reason in {"readTimeout", "transportTimeout", "totalTimeout"}:
                    response = claimError(504, "CLAIM_EXTRACT_TIMEOUT", "技术声明提取超时，请稍后重试。", requestId=requestId)
                else:
                    response = claimError(503, "CLAIM_EXTRACT_UNAVAILABLE", "技术声明提取暂不可用，请稍后重试。", requestId=requestId)
            except SQLAlchemyError as error:
                claimRouteLogger.warning("技术声明存储访问失败 method=%s reason=%s", request.method, type(error).__name__)
                response = claimError(503, "CLAIM_STORE_UNAVAILABLE", "暂时无法访问技术声明，请稍后重试。")
            response.headers["Cache-Control"] = "no-store"
            return response

        return handleClaimRequest


router = APIRouter(prefix="/api/v1/projects", route_class=ClaimRoute, tags=["技术声明"])


def buildClaimsResult(projectId: UUID, revision: int, rows: list[dict]) -> ProjectClaimsResult:
    """构造技术声明列表响应并汇总已确认条数与就绪状态。"""
    items = [ProjectClaimItem.model_validate(row) for row in rows]
    confirmedCount = sum(1 for item in items if item.status == "confirmed")
    status = "ready" if items else ("extracting" if isProjectExtracting(projectId) else "empty")
    return ProjectClaimsResult(
        projectId=projectId,
        projectRevision=revision,
        status=status,
        confirmedCount=confirmedCount,
        claims=items,
    )


@router.get("/{projectId}/claims", response_model=ProjectClaimsResult, responses=readErrors)
async def getProjectClaims(
    projectId: UUID,
    request: Request,
    user: Annotated[PublicUser, Depends(requireCurrentUser)],
) -> ProjectClaimsResult:
    """返回当前项目最新修订下已保存的技术声明列表。"""
    projectRow, claimRows = await fetchProjectAndClaims(
        request.app.state.engine, userId=user.userId, projectId=projectId,
    )
    return buildClaimsResult(projectId, int(projectRow["revision"]), claimRows)


@router.post(
    "/{projectId}/claim-extractions",
    response_model=ProjectClaimsResult,
    dependencies=[Depends(checkOrigin)],
    responses=extractErrors,
)
async def extractProjectClaims(
    projectId: UUID,
    request: Request,
    user: Annotated[PublicUser, Depends(requireCurrentUser)],
    payload: ClaimExtractionInput | None = None,
) -> ProjectClaimsResult:
    """按当前项目修订提取并保存技术声明；同修订已有声明且非强制时直接复用。"""
    options = payload or ClaimExtractionInput()
    revision, claimRows = await extractAndStoreProjectClaims(
        request.app.state.engine,
        userId=user.userId,
        projectId=projectId,
        expectedRevision=options.expectedRevision,
        force=options.force,
    )
    return buildClaimsResult(projectId, revision, claimRows)
