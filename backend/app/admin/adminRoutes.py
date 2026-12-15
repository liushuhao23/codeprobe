"""运营后台 HTTP 路由（/api/v1/admin）：管理员认证、用户管理、积分管理、全站 Token 看板与审计日志。"""

from datetime import date
from logging import getLogger
from typing import Annotated
from uuid import UUID, uuid4

from fastapi import APIRouter, Depends, Query, Request, Response
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from fastapi.routing import APIRoute
from sqlalchemy.exc import SQLAlchemyError

from app.admin.adminAuth import (
    AdminError, PublicAdmin, adminSessionCookie, checkAdminOrigin, clearAdminCookie,
    generateAdminSessionToken, requireCurrentAdmin, setAdminCookie, verifyAdminCredentials,
)
from app.admin.adminModels import (
    AdminAuditLogListResult, AdminCampaignCreateInput, AdminCampaignItem, AdminCampaignListResult,
    AdminCampaignUpdateInput, AdminCheckInSettingsUpdateInput, AdminCheckInSettingsView,
    AdminLoginInput, AdminPointAccountListResult, AdminPointAdjustInput,
    AdminPointAdjustResult, AdminPointSettingsUpdateInput, AdminPointSettingsView,
    AdminUsageSummary, AdminUserDetail, AdminUserListResult, AdminUserStatusUpdateInput,
)
from app.admin.adminService import (
    adjustUserPoints, createAdminCampaign, getAdminPointSettings, getAdminUserDetail,
    getAdminUserPointLedger, listAdminAuditLogs, listAdminCampaigns, listAdminPointAccounts,
    listAdminUsers, summarizeAdminUsage, updateAdminCampaign, updateAdminPointSettings,
    updateAdminUserStatus,
)
from app.contracts import ErrorResponse
from app.payments.alipayConfig import AlipayConfigError
from app.payments.paymentModels import (
    AdminPaymentOrderListResponse,
    AdminPaymentSwitchUpdateInput,
    AdminPaymentSwitchView,
    AdminReconcileRefundRequest,
    AdminReconcileRefundResponse,
    QueryWebPayOrderResponse,
    QueryWebPayRefundResponse,
    RefundWebPayOrderRequest,
    RefundWebPayOrderResponse,
)
from app.payments.paymentService import (
    PaymentServiceError,
    getAdminPaymentSwitch,
    listAdminPaymentOrders,
    queryWebPayOrder,
    queryWebPayRefund,
    reconcileAdminRefund,
    refundWebPayOrder,
    updateAdminPaymentSwitch,
)
from app.points.checkInService import getAdminCheckInSettings, updateAdminCheckInSettings
from app.points.pointModels import PointLedgerResult
from app.points.pointService import PointError
from app.site.siteModels import AdminSiteSettingsUpdateInput, AdminSiteSettingsView
from app.site.siteService import getAdminSiteSettings, updateAdminSiteSettings

adminRouteLogger = getLogger("uvicorn.error.adminRoutes")
adminErrors = {code: {"model": ErrorResponse} for code in (401, 403, 404, 409, 422, 502, 503, 504)}


def adminErrorResponse(statusCode: int, code: str, message: str) -> JSONResponse:
    body = ErrorResponse(code=code, message=message, requestId=str(uuid4())).model_dump()
    return JSONResponse(status_code=statusCode, content=body)


class AdminRoute(APIRoute):
    """统一运营后台异常映射并禁用所有后台响应缓存。"""

    def get_route_handler(self):
        runRoute = super().get_route_handler()

        async def handleAdminRequest(request: Request) -> Response:
            try:
                response = await runRoute(request)
            except AdminError as error:
                response = adminErrorResponse(error.statusCode, error.code, error.message)
            except PointError as error:
                response = adminErrorResponse(error.statusCode, error.code, error.message)
            except PaymentServiceError as error:
                response = adminErrorResponse(error.statusCode, error.code, error.message)
            except AlipayConfigError as error:
                adminRouteLogger.warning("后台支付宝配置异常 reason=%s", error)
                response = adminErrorResponse(503, "ALIPAY_CONFIG_ERROR", "支付宝支付配置不可用，请联系管理员。")
            except RequestValidationError:
                response = adminErrorResponse(422, "ADMIN_INVALID_INPUT", "请求参数格式无效，请检查后重试。")
            except SQLAlchemyError as error:
                adminRouteLogger.warning("后台数据库异常 method=%s reason=%s", request.method, type(error).__name__)
                response = adminErrorResponse(503, "ADMIN_UNAVAILABLE", "管理服务暂时不可用，请稍后重试。")
            response.headers["Cache-Control"] = "no-store"
            return response

        return handleAdminRequest


router = APIRouter(prefix="/api/v1/admin", route_class=AdminRoute, tags=["运营后台"])


# ==================== 管理员认证 ====================

@router.post("/auth/login", response_model=PublicAdmin, dependencies=[Depends(checkAdminOrigin)], responses=adminErrors)
async def adminLogin(payload: AdminLoginInput, request: Request, response: Response) -> PublicAdmin:
    """管理员独立登录并签发专用 HttpOnly Cookie。"""
    admin = await verifyAdminCredentials(
        request.app.state.engine,
        username=payload.username,
        password=payload.password,
    )
    token = generateAdminSessionToken()
    await request.app.state.adminStore.issue(
        token, admin.adminId, request.cookies.get(adminSessionCookie),
    )
    setAdminCookie(response, token)
    return admin


@router.post("/auth/logout", status_code=204, dependencies=[Depends(checkAdminOrigin)], responses=adminErrors)
async def adminLogout(request: Request, response: Response) -> Response:
    """撤销当前管理员会话并清除 Cookie。"""
    await request.app.state.adminStore.revoke(request.cookies.get(adminSessionCookie))
    clearAdminCookie(response)
    response.status_code = 204
    return response


@router.get("/me", response_model=PublicAdmin, responses=adminErrors)
async def getAdminMe(admin: Annotated[PublicAdmin, Depends(requireCurrentAdmin)]) -> PublicAdmin:
    """返回当前登录管理员信息。"""
    return admin


# ==================== 一、用户管理（与积分管理独立） ====================

@router.get("/users", response_model=AdminUserListResult, responses=adminErrors)
async def getAdminUsers(
    request: Request,
    _admin: Annotated[PublicAdmin, Depends(requireCurrentAdmin)],
    keyword: str | None = Query(default=None, max_length=64),
    isActive: bool | None = Query(default=None),
    page: int = Query(default=1, ge=1),
    pageSize: int = Query(default=20, ge=1, le=50),
) -> AdminUserListResult:
    """分页查询普通用户列表与活跃状态。"""
    return await listAdminUsers(
        request.app.state.engine, keyword=keyword, isActive=isActive, page=page, pageSize=pageSize,
    )


@router.get("/users/{userId}", response_model=AdminUserDetail, responses=adminErrors)
async def getAdminUser(
    userId: UUID,
    request: Request,
    _admin: Annotated[PublicAdmin, Depends(requireCurrentAdmin)],
) -> AdminUserDetail:
    """查看单个用户基础统计详情（不含正文）。"""
    return await getAdminUserDetail(request.app.state.engine, userId=userId)


@router.patch(
    "/users/{userId}",
    response_model=AdminUserDetail,
    dependencies=[Depends(checkAdminOrigin)],
    responses=adminErrors,
)
async def patchAdminUserStatus(
    userId: UUID,
    payload: AdminUserStatusUpdateInput,
    request: Request,
    admin: Annotated[PublicAdmin, Depends(requireCurrentAdmin)],
) -> AdminUserDetail:
    """启用或停用普通用户账号，停用时立即强制下线并写审计日志。"""
    return await updateAdminUserStatus(
        request.app.state.engine,
        admin=admin,
        userId=userId,
        payload=payload,
        requestId=str(uuid4()),
    )


# ==================== 二、积分管理（账户与调分、定价配置、优惠活动） ====================

@router.get("/points/accounts", response_model=AdminPointAccountListResult, responses=adminErrors)
async def getAdminPointAccounts(
    request: Request,
    _admin: Annotated[PublicAdmin, Depends(requireCurrentAdmin)],
    keyword: str | None = Query(default=None, max_length=64),
    page: int = Query(default=1, ge=1),
    pageSize: int = Query(default=20, ge=1, le=50),
) -> AdminPointAccountListResult:
    """分页查询用户双桶积分账户列表。"""
    return await listAdminPointAccounts(
        request.app.state.engine, keyword=keyword, page=page, pageSize=pageSize,
    )


@router.get("/users/{userId}/points/ledger", response_model=PointLedgerResult, responses=adminErrors)
async def getAdminPointLedger(
    userId: UUID,
    request: Request,
    _admin: Annotated[PublicAdmin, Depends(requireCurrentAdmin)],
    limit: int = Query(default=20, ge=1, le=50),
    cursor: str | None = Query(default=None),
) -> PointLedgerResult:
    """按游标分页查询指定用户的不可变积分流水。"""
    return await getAdminUserPointLedger(
        request.app.state.engine, userId=userId, limit=limit, cursor=cursor,
    )


@router.post(
    "/users/{userId}/points/adjustments",
    response_model=AdminPointAdjustResult,
    dependencies=[Depends(checkAdminOrigin)],
    responses=adminErrors,
)
async def postAdminPointAdjustment(
    userId: UUID,
    payload: AdminPointAdjustInput,
    request: Request,
    admin: Annotated[PublicAdmin, Depends(requireCurrentAdmin)],
) -> AdminPointAdjustResult:
    """管理员幂等人工调分（赠送/购买双桶、防负余额、写流水与审计日志）。"""
    return await adjustUserPoints(
        request.app.state.engine,
        admin=admin,
        userId=userId,
        payload=payload,
        requestId=str(uuid4()),
    )


@router.get("/points/settings", response_model=AdminPointSettingsView, responses=adminErrors)
async def getPointSettingsRoute(
    request: Request,
    _admin: Annotated[PublicAdmin, Depends(requireCurrentAdmin)],
) -> AdminPointSettingsView:
    """查询积分基准定价配置。"""
    return await getAdminPointSettings(request.app.state.engine)


@router.patch(
    "/points/settings",
    response_model=AdminPointSettingsView,
    dependencies=[Depends(checkAdminOrigin)],
    responses=adminErrors,
)
async def patchPointSettingsRoute(
    payload: AdminPointSettingsUpdateInput,
    request: Request,
    admin: Annotated[PublicAdmin, Depends(requireCurrentAdmin)],
) -> AdminPointSettingsView:
    """修改注册赠分与报告基准原价（带乐观锁 version 校验）。"""
    return await updateAdminPointSettings(
        request.app.state.engine,
        admin=admin,
        payload=payload,
        requestId=str(uuid4()),
    )


@router.get(
    "/points/checkin-settings",
    response_model=AdminCheckInSettingsView,
    responses=adminErrors,
)
async def getCheckInSettingsRoute(
    request: Request,
    _admin: Annotated[PublicAdmin, Depends(requireCurrentAdmin)],
) -> AdminCheckInSettingsView:
    """查询每日签到开关、单日/第7天奖励与赠送积分封顶配置。"""
    return await getAdminCheckInSettings(request.app.state.engine)


@router.patch(
    "/points/checkin-settings",
    response_model=AdminCheckInSettingsView,
    dependencies=[Depends(checkAdminOrigin)],
    responses=adminErrors,
)
async def patchCheckInSettingsRoute(
    payload: AdminCheckInSettingsUpdateInput,
    request: Request,
    admin: Annotated[PublicAdmin, Depends(requireCurrentAdmin)],
) -> AdminCheckInSettingsView:
    """修改每日签到开关与奖励规则（实时生效并写入运营审计日志）。"""
    return await updateAdminCheckInSettings(
        request.app.state.engine,
        admin=admin,
        payload=payload,
        requestId=str(uuid4()),
    )


@router.get("/campaigns", response_model=AdminCampaignListResult, responses=adminErrors)
async def getCampaignsRoute(
    request: Request,
    _admin: Annotated[PublicAdmin, Depends(requireCurrentAdmin)],
) -> AdminCampaignListResult:
    """查看全部优惠活动列表与名额使用情况。"""
    return await listAdminCampaigns(request.app.state.engine)


@router.post(
    "/campaigns",
    response_model=AdminCampaignItem,
    status_code=201,
    dependencies=[Depends(checkAdminOrigin)],
    responses=adminErrors,
)
async def postCampaignRoute(
    payload: AdminCampaignCreateInput,
    request: Request,
    admin: Annotated[PublicAdmin, Depends(requireCurrentAdmin)],
) -> AdminCampaignItem:
    """新建优惠活动。"""
    return await createAdminCampaign(
        request.app.state.engine,
        admin=admin,
        payload=payload,
        requestId=str(uuid4()),
    )


@router.patch(
    "/campaigns/{campaignId}",
    response_model=AdminCampaignItem,
    dependencies=[Depends(checkAdminOrigin)],
    responses=adminErrors,
)
async def patchCampaignRoute(
    campaignId: UUID,
    payload: AdminCampaignUpdateInput,
    request: Request,
    admin: Annotated[PublicAdmin, Depends(requireCurrentAdmin)],
) -> AdminCampaignItem:
    """编辑或启停优惠活动（带乐观锁 version 校验）。"""
    return await updateAdminCampaign(
        request.app.state.engine,
        admin=admin,
        campaignId=campaignId,
        payload=payload,
        requestId=str(uuid4()),
    )


# ==================== 三、全站北京时间 Token 看板与审计日志 ====================

@router.get("/usage", response_model=AdminUsageSummary, responses=adminErrors)
async def getAdminUsageRoute(
    request: Request,
    _admin: Annotated[PublicAdmin, Depends(requireCurrentAdmin)],
    startDate: date | None = Query(default=None),
    endDate: date | None = Query(default=None),
) -> AdminUsageSummary:
    """按北京时间日期区间汇总全站模型 Token 消耗（按天、按模型、按业务环节）。"""
    return await summarizeAdminUsage(
        request.app.state.engine, startDate=startDate, endDate=endDate,
    )


@router.get("/audit-logs", response_model=AdminAuditLogListResult, responses=adminErrors)
async def getAdminAuditLogsRoute(
    request: Request,
    _admin: Annotated[PublicAdmin, Depends(requireCurrentAdmin)],
    action: str | None = Query(default=None, max_length=48),
    page: int = Query(default=1, ge=1),
    pageSize: int = Query(default=20, ge=1, le=50),
) -> AdminAuditLogListResult:
    """分页查询运营后台操作审计日志。"""
    return await listAdminAuditLogs(
        request.app.state.engine, action=action, page=page, pageSize=pageSize,
    )


# ==================== 四、充值订单与支付宝退款管理 ====================

@router.get("/payments/switch", response_model=AdminPaymentSwitchView, responses=adminErrors)
async def getAdminPaymentSwitchRoute(
    request: Request,
    _admin: Annotated[PublicAdmin, Depends(requireCurrentAdmin)],
) -> AdminPaymentSwitchView:
    """查询当前在线支付功能开关与环境就绪状态。"""
    return await getAdminPaymentSwitch(
        request.app.state.engine,
        alipayClient=getattr(request.app.state, "alipayClient", None),
    )


@router.patch(
    "/payments/switch",
    response_model=AdminPaymentSwitchView,
    dependencies=[Depends(checkAdminOrigin)],
    responses=adminErrors,
)
async def patchAdminPaymentSwitchRoute(
    payload: AdminPaymentSwitchUpdateInput,
    request: Request,
    admin: Annotated[PublicAdmin, Depends(requireCurrentAdmin)],
) -> AdminPaymentSwitchView:
    """开启/关闭在线支付功能或修改自定义充值最低积分（实时生效，写运营审计日志）。"""
    return await updateAdminPaymentSwitch(
        request.app.state.engine,
        enabled=payload.enabled,
        minCustomRechargePoints=payload.minCustomPoints,
        reason=payload.reason,
        admin=admin,
        requestId=str(uuid4()),
        alipayClient=getattr(request.app.state, "alipayClient", None),
    )


@router.get("/payments/orders", response_model=AdminPaymentOrderListResponse, responses=adminErrors)
async def getAdminPaymentOrdersRoute(
    request: Request,
    _admin: Annotated[PublicAdmin, Depends(requireCurrentAdmin)],
    status: str | None = Query(default=None, max_length=32),
    keyword: str | None = Query(default=None, max_length=128),
    page: int = Query(default=1, ge=1),
    pageSize: int = Query(default=20, ge=1, le=50),
) -> AdminPaymentOrderListResponse:
    """分页查询全站支付宝充值订单、归属用户与退款记录。"""
    return await listAdminPaymentOrders(
        request.app.state.engine,
        status=status,
        keyword=keyword,
        page=page,
        pageSize=pageSize,
    )


@router.post(
    "/payments/orders/{outTradeNo}/query",
    response_model=QueryWebPayOrderResponse,
    dependencies=[Depends(checkAdminOrigin)],
    responses=adminErrors,
)
async def queryAdminPaymentOrderRoute(
    outTradeNo: str,
    request: Request,
    _admin: Annotated[PublicAdmin, Depends(requireCurrentAdmin)],
) -> QueryWebPayOrderResponse:
    """管理员主动向支付宝查单并幂等补账。"""
    return await queryWebPayOrder(
        request.app.state.engine,
        outTradeNo=outTradeNo,
        userId=None,
        alipayClient=getattr(request.app.state, "alipayClient", None),
    )


@router.post(
    "/payments/orders/{outTradeNo}/refund",
    response_model=RefundWebPayOrderResponse,
    dependencies=[Depends(checkAdminOrigin)],
    responses=adminErrors,
)
async def refundAdminPaymentOrderRoute(
    outTradeNo: str,
    payload: RefundWebPayOrderRequest,
    request: Request,
    admin: Annotated[PublicAdmin, Depends(requireCurrentAdmin)],
) -> RefundWebPayOrderResponse:
    """管理员发起全额或部分退款：校验并预扣购买积分、调支付宝退款并写审计日志。"""
    return await refundWebPayOrder(
        request.app.state.engine,
        outTradeNo=outTradeNo,
        refundAmount=payload.refundAmount,
        outRequestNo=payload.outRequestNo,
        refundReason=payload.refundReason,
        admin=admin,
        requestId=str(uuid4()),
        alipayClient=getattr(request.app.state, "alipayClient", None),
    )


@router.post(
    "/payments/orders/{outTradeNo}/refunds/{outRequestNo}/query",
    response_model=QueryWebPayRefundResponse,
    dependencies=[Depends(checkAdminOrigin)],
    responses=adminErrors,
)
async def queryAdminPaymentRefundRoute(
    outTradeNo: str,
    outRequestNo: str,
    request: Request,
    _admin: Annotated[PublicAdmin, Depends(requireCurrentAdmin)],
) -> QueryWebPayRefundResponse:
    """管理员主动向支付宝同步单笔退款状态（会更新退款与积分账务，必须走 POST + 来源校验）。"""
    return await queryWebPayRefund(
        request.app.state.engine,
        outTradeNo=outTradeNo,
        outRequestNo=outRequestNo,
        alipayClient=getattr(request.app.state, "alipayClient", None),
    )


@router.post(
    "/payments/orders/{outTradeNo}/refunds/{outRequestNo}/reconcile",
    response_model=AdminReconcileRefundResponse,
    dependencies=[Depends(checkAdminOrigin)],
    responses=adminErrors,
)
async def reconcileAdminPaymentRefundRoute(
    outTradeNo: str,
    outRequestNo: str,
    payload: AdminReconcileRefundRequest,
    request: Request,
    admin: Annotated[PublicAdmin, Depends(requireCurrentAdmin)],
) -> AdminReconcileRefundResponse:
    """管理员对超期未决或账务冲突退款单执行人工核对结单，并记录审计日志。"""
    return await reconcileAdminRefund(
        request.app.state.engine,
        outTradeNo=outTradeNo,
        outRequestNo=outRequestNo,
        resolution=payload.resolution,
        reason=payload.reason,
        admin=admin,
        requestId=str(uuid4()),
    )


# ==================== 五、站点基础设置（网页项目名称） ====================

@router.get("/site/settings", response_model=AdminSiteSettingsView, responses=adminErrors)
async def getAdminSiteSettingsRoute(
    request: Request,
    _admin: Annotated[PublicAdmin, Depends(requireCurrentAdmin)],
) -> AdminSiteSettingsView:
    """查询当前网页项目名称与配置版本号。"""
    return await getAdminSiteSettings(request.app.state.engine)


@router.patch(
    "/site/settings",
    response_model=AdminSiteSettingsView,
    dependencies=[Depends(checkAdminOrigin)],
    responses=adminErrors,
)
async def patchAdminSiteSettingsRoute(
    payload: AdminSiteSettingsUpdateInput,
    request: Request,
    admin: Annotated[PublicAdmin, Depends(requireCurrentAdmin)],
) -> AdminSiteSettingsView:
    """修改网页项目名称（带乐观锁 version 校验，实时生效并写入审计日志）。"""
    return await updateAdminSiteSettings(
        request.app.state.engine,
        admin=admin,
        payload=payload,
        requestId=str(uuid4()),
    )
