"""仅用于识别项目原文，不创建或查找项目记录。"""

from logging import getLogger
from time import monotonic
from typing import Annotated
from uuid import uuid4

from fastapi import APIRouter, Depends, Request, Response
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from fastapi.routing import APIRoute
from sqlalchemy.exc import SQLAlchemyError

from app.auth.authRoutes import AuthFailure, PublicUser, checkOrigin, requireCurrentUser
from app.contracts import ErrorResponse
from app.projects.projectParseModels import ProjectParseInput, ProjectParseResult
from app.projects.projectParser import (
    ProjectModelError, getProjectModel, parseProjectText, persistCollectedUsage,
)

parseLogger = getLogger("uvicorn.error.projectParse")


class ProjectParseRoute(APIRoute):
    """项目识别使用独立错误语义，所有响应禁止缓存。"""

    def get_route_handler(self):
        """封装路由响应，不回传输入值、供应商错误或内部异常。"""
        runRoute = super().get_route_handler()

        async def handleParseRequest(request: Request) -> Response:
            """将识别失败映射到公开错误，并在服务端记录安全诊断。"""
            startedAt = monotonic()
            try:
                response = await runRoute(request)
            except (AuthFailure, RequestValidationError, ProjectModelError, SQLAlchemyError) as error:
                if isinstance(error, AuthFailure):
                    failure = error
                elif isinstance(error, RequestValidationError):
                    failure = AuthFailure(422, "INVALID_PROJECT_PARSE_INPUT", "请输入 1～6000 个字符的项目描述。")
                elif isinstance(error, ProjectModelError) and error.reason in {
                    "readTimeout", "transportTimeout", "totalTimeout",
                }:
                    failure = AuthFailure(
                        504, "PROJECT_PARSE_TIMEOUT", "项目识别超时，未保存任何内容。请稍后重试，或继续手动填写。",
                    )
                else:
                    failure = AuthFailure(503, "PROJECT_PARSE_UNAVAILABLE", "项目识别暂不可用，请手动填写或稍后重试。")
                requestId = str(uuid4())
                if isinstance(error, (ProjectModelError, SQLAlchemyError)):
                    if isinstance(error, ProjectModelError):
                        stage, reason, upstreamStatus = error.stage, error.reason, error.upstreamStatus
                    else:
                        stage, reason, upstreamStatus = "database", "queryFailed", None
                    parseLogger.warning(
                        "项目识别失败 requestId=%s stage=%s reason=%s elapsedMs=%d upstreamStatus=%s",
                        requestId, stage, reason, int((monotonic() - startedAt) * 1000),
                        upstreamStatus if upstreamStatus is not None else "-",
                    )
                response = JSONResponse(
                    status_code=failure.statusCode,
                    content=ErrorResponse(
                        code=failure.code, message=failure.message, requestId=requestId
                    ).model_dump(),
                )
            response.headers["Cache-Control"] = "no-store"
            return response

        return handleParseRequest


router = APIRouter(prefix="/api/v1/projects", route_class=ProjectParseRoute, tags=["项目识别"])


@router.post(
    "/parse",
    dependencies=[Depends(checkOrigin)],
    responses={code: {"model": ErrorResponse} for code in (401, 403, 422, 503, 504)},
)
async def parseProject(
    payload: ProjectParseInput,
    request: Request,
    user: Annotated[PublicUser, Depends(requireCurrentUser)],
) -> ProjectParseResult:
    """只识别当前请求原文，不扣次数也不创建项目，并将真实模型消耗写入统一 Token 账本。"""
    usageCollector: list[dict] = []
    model = getProjectModel(usageCollector=usageCollector, usageNodeName="projectParse")
    if model is None:
        raise ProjectModelError("configuration", "modelUnavailable")

    try:
        return await parseProjectText(payload.text, model)
    finally:
        await persistCollectedUsage(
            getattr(request.app.state, "engine", None),
            userId=user.userId,
            events=usageCollector,
        )
