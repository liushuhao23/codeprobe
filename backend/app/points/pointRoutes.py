"""用户端积分余额与不可变流水查询 HTTP 接口。"""

from logging import getLogger
from typing import Annotated
from uuid import uuid4

from fastapi import APIRouter, Depends, Query, Request, Response
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from fastapi.routing import APIRoute
from sqlalchemy.exc import SQLAlchemyError

from app.auth.authRoutes import AuthFailure, PublicUser, checkOrigin, requireCurrentUser
from app.contracts import ErrorResponse
from app.points.checkInService import getDailyCheckInStatus, performDailyCheckIn
from app.points.pointModels import (
    DailyCheckInActionResult,
    DailyCheckInStatusView,
    PointLedgerResult,
    PointsAccountView,
)
from app.points.pointService import PointError, getPointsAccountSummary, listUserPointLedger

pointRouteLogger = getLogger("uvicorn.error.pointRoutes")
readErrors = {code: {"model": ErrorResponse} for code in (401, 422, 503)}
writeErrors = {code: {"model": ErrorResponse} for code in (401, 403, 409, 422, 503)}


def pointErrorResponse(statusCode: int, code: str, message: str, *, extra: dict | None = None) -> JSONResponse:
    """构造统一公开错误响应（可选附带最新报价或差额）。"""
    body = ErrorResponse(code=code, message=message, requestId=str(uuid4())).model_dump()
    if extra:
        body.update(extra)
    return JSONResponse(status_code=statusCode, content=body)


class PointRoute(APIRoute):
    """统一积分接口错误映射并禁用缓存。"""

    def get_route_handler(self):
        runRoute = super().get_route_handler()

        async def handlePointRequest(request: Request) -> Response:
            try:
                response = await runRoute(request)
            except AuthFailure as error:
                response = pointErrorResponse(error.statusCode, error.code, error.message)
            except PointError as error:
                response = pointErrorResponse(error.statusCode, error.code, error.message, extra=error.extra)
            except RequestValidationError:
                response = pointErrorResponse(422, "INVALID_POINTS_INPUT", "积分查询参数无效。")
            except SQLAlchemyError as error:
                pointRouteLogger.warning("积分数据库异常 method=%s reason=%s", request.method, type(error).__name__)
                response = pointErrorResponse(503, "POINTS_UNAVAILABLE", "积分服务暂时不可用，请稍后重试。")
            response.headers["Cache-Control"] = "no-store"
            return response

        return handlePointRequest


router = APIRouter(prefix="/api/v1/points", route_class=PointRoute, tags=["用户积分"])


@router.get("/me", response_model=PointsAccountView, responses=readErrors)
async def getMyPoints(
    request: Request,
    user: Annotated[PublicUser, Depends(requireCurrentUser)],
) -> PointsAccountView:
    """返回本人可用总余额、赠送/购买余额及当前报告原价与充值比例。"""
    return await getPointsAccountSummary(request.app.state.engine, userId=user.userId)


@router.get("/ledger", response_model=PointLedgerResult, responses=readErrors)
async def getMyPointLedger(
    request: Request,
    user: Annotated[PublicUser, Depends(requireCurrentUser)],
    limit: int = Query(default=20, ge=1, le=50),
    cursor: str | None = Query(default=None),
) -> PointLedgerResult:
    """按游标分页返回本人不可变积分流水明细。"""
    return await listUserPointLedger(
        request.app.state.engine,
        userId=user.userId,
        limit=limit,
        cursor=cursor,
    )


@router.get("/checkin/status", response_model=DailyCheckInStatusView, responses=readErrors)
async def getMyCheckInStatus(
    request: Request,
    user: Annotated[PublicUser, Depends(requireCurrentUser)],
) -> DailyCheckInStatusView:
    """只读返回当前登录用户今日签到状态、7 天连签进度与赠送积分封顶信息。"""
    return await getDailyCheckInStatus(request.app.state.engine, userId=user.userId)


@router.post(
    "/checkin",
    response_model=DailyCheckInActionResult,
    dependencies=[Depends(checkOrigin)],
    responses=writeErrors,
)
async def doMyDailyCheckIn(
    request: Request,
    user: Annotated[PublicUser, Depends(requireCurrentUser)],
) -> DailyCheckInActionResult:
    """执行今日每日签到（按北京时间自然日严格幂等，赠送积分达封顶时仅记录连签不加分）。"""
    return await performDailyCheckIn(request.app.state.engine, userId=user.userId)
