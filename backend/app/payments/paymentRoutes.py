"""支付宝网页收款用户端 HTTP 接口与支付宝异步通知入口。"""

from logging import getLogger
from typing import Annotated
from uuid import uuid4

from fastapi import APIRouter, Depends, Query, Request, Response
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse, PlainTextResponse, RedirectResponse
from fastapi.routing import APIRoute
from sqlalchemy.exc import SQLAlchemyError

from app.auth.authLimits import consumeAuthBudget
from app.auth.authRoutes import AuthFailure, PublicUser, checkOrigin, requireCurrentUser
from app.contracts import ErrorResponse
from app.payments.alipayConfig import AlipayConfigError, buildDefaultReturnUrl
from app.payments.paymentModels import (
    CloseWebPayOrderResponse,
    CreateWebPayOrderRequest,
    CreateWebPayOrderResponse,
    PaymentOrderListResponse,
    PaymentOrderView,
    QueryWebPayOrderResponse,
    RechargePackagesResponse,
)
from app.payments.paymentService import (
    PaymentServiceError,
    closeWebPayOrder,
    createRechargeOrder,
    getLocalOrder,
    getRechargePackagesConfig,
    handleAlipayNotify,
    listUserOrders,
    queryWebPayOrder,
)

paymentRouteLogger = getLogger("uvicorn.error.paymentRoutes")
paymentApiErrors = {code: {"model": ErrorResponse} for code in (401, 403, 404, 409, 422, 429, 502, 503, 504)}


def paymentErrorResponse(statusCode: int, code: str, message: str) -> JSONResponse:
    """构造统一的支付公开错误响应。"""
    body = ErrorResponse(code=code, message=message, requestId=str(uuid4())).model_dump()
    return JSONResponse(status_code=statusCode, content=body)


class PaymentApiRoute(APIRoute):
    """统一支付 JSON 接口错误映射并禁用缓存。"""

    def get_route_handler(self):
        runRoute = super().get_route_handler()

        async def handlePaymentRequest(request: Request) -> Response:
            try:
                response = await runRoute(request)
            except AuthFailure as error:
                response = paymentErrorResponse(error.statusCode, error.code, error.message)
            except PaymentServiceError as error:
                response = paymentErrorResponse(error.statusCode, error.code, error.message)
            except AlipayConfigError as error:
                paymentRouteLogger.warning("支付宝配置异常 reason=%s", error)
                response = paymentErrorResponse(503, "ALIPAY_CONFIG_ERROR", "支付宝支付配置不可用，请联系管理员。")
            except RequestValidationError:
                response = paymentErrorResponse(422, "INVALID_PAYMENT_INPUT", "支付请求参数格式无效。")
            except SQLAlchemyError as error:
                paymentRouteLogger.warning("支付数据库异常 method=%s reason=%s", request.method, type(error).__name__)
                response = paymentErrorResponse(503, "PAYMENT_DB_UNAVAILABLE", "支付服务暂时不可用，请稍后重试。")
            response.headers["Cache-Control"] = "no-store"
            return response

        return handlePaymentRequest


apiRouter = APIRouter(prefix="/api/v1/payments/alipay", route_class=PaymentApiRoute, tags=["支付宝网页收款"])
pageRouter = APIRouter(prefix="/payments/alipay", tags=["支付宝网页收款回跳"])


def getOptionalAlipayClient(request: Request):
    """允许测试或应用状态注入支付宝客户端，默认按运行时配置构建。"""
    return getattr(request.app.state, "alipayClient", None)


@apiRouter.get("/packages", response_model=RechargePackagesResponse, responses=paymentApiErrors)
async def getPackagesEndpoint(request: Request) -> RechargePackagesResponse:
    """返回当前在线充值开关、充值比例与服务端锁定的充值档位列表。"""
    return await getRechargePackagesConfig(
        request.app.state.engine,
        alipayClient=getOptionalAlipayClient(request),
    )


@apiRouter.post(
    "/orders",
    status_code=201,
    response_model=CreateWebPayOrderResponse,
    dependencies=[Depends(checkOrigin)],
    responses=paymentApiErrors,
)
async def createOrderEndpoint(
    payload: CreateWebPayOrderRequest,
    request: Request,
    user: Annotated[PublicUser, Depends(requireCurrentUser)],
) -> CreateWebPayOrderResponse:
    """创建或幂等复用当前用户的充值订单，并返回自动提交 HTML 支付表单。"""
    retryAfter = await consumeAuthBudget(
        request.app.state.engine,
        [(f"pay:create:{user.userId}", 10)],
        durationSeconds=60,
    )
    if retryAfter is not None:
        raise PaymentServiceError(429, "PAYMENT_RATE_LIMITED", f"发起充值过于频繁，请 {retryAfter} 秒后再试。")
    return await createRechargeOrder(
        request.app.state.engine,
        userId=user.userId,
        packageCode=payload.packageCode,
        customPoints=payload.customPoints,
        idempotencyKey=payload.idempotencyKey,
        returnPath=payload.returnPath,
        alipayClient=getOptionalAlipayClient(request),
    )


@apiRouter.get("/orders", response_model=PaymentOrderListResponse, responses=paymentApiErrors)
async def listOrdersEndpoint(
    request: Request,
    user: Annotated[PublicUser, Depends(requireCurrentUser)],
    limit: int = Query(default=20, ge=1, le=50),
) -> PaymentOrderListResponse:
    """查询当前登录用户的最近充值订单列表。"""
    orders = await listUserOrders(request.app.state.engine, userId=user.userId, limit=limit)
    return PaymentOrderListResponse(orders=orders)


@apiRouter.get("/orders/{outTradeNo}", response_model=PaymentOrderView, responses=paymentApiErrors)
async def getOrderEndpoint(
    outTradeNo: str,
    request: Request,
    user: Annotated[PublicUser, Depends(requireCurrentUser)],
) -> PaymentOrderView:
    """查询当前登录用户本人的本地订单状态。"""
    return await getLocalOrder(request.app.state.engine, outTradeNo=outTradeNo, userId=user.userId)


@apiRouter.post(
    "/orders/{outTradeNo}/query",
    response_model=QueryWebPayOrderResponse,
    dependencies=[Depends(checkOrigin)],
    responses=paymentApiErrors,
)
async def queryOrderEndpoint(
    outTradeNo: str,
    request: Request,
    user: Annotated[PublicUser, Depends(requireCurrentUser)],
) -> QueryWebPayOrderResponse:
    """主动向支付宝查单并幂等同步本人订单状态与购买积分入账。"""
    retryAfter = await consumeAuthBudget(
        request.app.state.engine,
        [(f"pay:query:{user.userId}", 30)],
        durationSeconds=60,
    )
    if retryAfter is not None:
        raise PaymentServiceError(429, "PAYMENT_RATE_LIMITED", f"查询支付状态过于频繁，请 {retryAfter} 秒后再试。")
    return await queryWebPayOrder(
        request.app.state.engine,
        outTradeNo=outTradeNo,
        userId=user.userId,
        alipayClient=getOptionalAlipayClient(request),
    )


@apiRouter.post(
    "/orders/{outTradeNo}/close",
    response_model=CloseWebPayOrderResponse,
    dependencies=[Depends(checkOrigin)],
    responses=paymentApiErrors,
)
async def closeOrderEndpoint(
    outTradeNo: str,
    request: Request,
    user: Annotated[PublicUser, Depends(requireCurrentUser)],
) -> CloseWebPayOrderResponse:
    """关闭当前登录用户本人的未支付订单。"""
    return await closeWebPayOrder(
        request.app.state.engine,
        outTradeNo=outTradeNo,
        userId=user.userId,
        alipayClient=getOptionalAlipayClient(request),
    )


@apiRouter.post("/notify", response_class=PlainTextResponse)
async def alipayNotifyEndpoint(request: Request) -> PlainTextResponse:
    """接收支付宝 POST 表单异步通知（严禁按 JSON 解析），验签通过后幂等入账并返回 success/fail。"""
    try:
        form = await request.form()
        formParams = {key: str(value) for key, value in form.items()}
    except Exception:
        return PlainTextResponse("fail", status_code=200)

    injectedClient = getOptionalAlipayClient(request)
    runtimeConfig = injectedClient.runtimeConfig if injectedClient is not None else None
    resultText = await handleAlipayNotify(
        request.app.state.engine,
        formParams,
        runtimeConfig=runtimeConfig,
    )
    return PlainTextResponse(resultText, status_code=200)


@pageRouter.get("/return")
async def redirectLegacyReturnPage(request: Request) -> RedirectResponse:
    """兼容旧回跳地址：将后端回跳请求安全转发至前端 Vue 支付确认页（前端不信任 URL 参数，统一服务端查单）。"""
    targetBase = buildDefaultReturnUrl()
    query = request.url.query
    targetUrl = f"{targetBase}?{query}" if query else targetBase
    return RedirectResponse(url=targetUrl, status_code=302, headers={"Cache-Control": "no-store"})


router = APIRouter()
router.include_router(apiRouter)
router.include_router(pageRouter)
